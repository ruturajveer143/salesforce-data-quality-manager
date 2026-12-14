import re
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple
import jellyfish
from app.matching.field_eligibility import extract_business_fields, extract_business_fields_detailed
from app.matching.normalizers import FREE_EMAIL_DOMAINS, NameStemmer, PhoneNormalizer
from app.matching.placeholders import (
    is_generic_website,
    is_placeholder_email,
    is_placeholder_phone,
)


@lru_cache(maxsize=16384)
def _metaphone_cached(tok: str) -> str:
    return jellyfish.metaphone(tok)


_EMAIL_SEP_TRANS = str.maketrans("", "", "._-")

STOP_TOKENS = {
    "the", "and", "for", "inc", "llc", "corp", "ltd", "limited",
    "company", "group", "global", "international", "solutions",
    "systems", "services", "technologies", "enterprises", "usa", "uk"
}

ALNUM_RE = re.compile(r"[^a-z0-9]")
VALID_STRATEGIES = {"EMAIL", "PHONE", "DOMAIN", "NAME", "COMPANY", "COMPOSITE"}


@dataclass
class BlockingConfig:
    strategies: FrozenSet[str] = field(
        default_factory=lambda: frozenset({"EMAIL", "PHONE", "DOMAIN", "NAME", "COMPANY", "COMPOSITE"})
    )
    max_block_size: int = 50
    mega_block_window: int = 8
    enable_phonetic: bool = True

    @classmethod
    def from_list(cls, names: Optional[List[str]] = None, max_block_size: int = 50) -> "BlockingConfig":
        if not names:
            return cls(max_block_size=max_block_size)
        upper = {n.strip().upper() for n in names if n and n.strip()}
        if "ALL" in upper or "DEFAULT" in upper:
            return cls(max_block_size=max_block_size)
        selected = frozenset(s for s in upper if s in VALID_STRATEGIES)
        if not selected:
            selected = frozenset({"EMAIL", "PHONE", "DOMAIN", "NAME", "COMPANY", "COMPOSITE"})
        return cls(strategies=selected, max_block_size=max_block_size)


class CandidateBlockingEngine:
    """
    Configurable multi-key blocking engine that replaces O(N^2) exhaustive scans
    while preserving deduplicated, explainable candidate pairs.
    """

    @staticmethod
    def _extract_name(record: Dict[str, Any]) -> str:
        for key in ("Name", "Title", "Subject"):
            val = record.get(key)
            if val and str(val).strip():
                return str(val).strip()
        first = str(record.get("FirstName") or "").strip()
        last = str(record.get("LastName") or "").strip()
        return f"{first} {last}".strip()

    @staticmethod
    def _extract_company(record: Dict[str, Any]) -> str:
        for key in ("Company", "Name"):
            val = record.get(key)
            if val and str(val).strip():
                return str(val).strip()
        return ""

    @staticmethod
    def _extract_email(record: Dict[str, Any]) -> str:
        for key in ("Email", "npe01__HomeEmail__c", "npe01__WorkEmail__c"):
            val = record.get(key)
            if val and str(val).strip():
                return str(val).strip().lower()
        return ""

    @staticmethod
    def _extract_phone(record: Dict[str, Any]) -> str:
        for key in ("Phone", "MobilePhone", "HomePhone", "Fax"):
            val = record.get(key)
            if val and str(val).strip():
                return str(val).strip()
        return ""

    @staticmethod
    def _extract_domain(record: Dict[str, Any], email: str) -> str:
        website = str(record.get("Website") or "").strip().lower()
        if is_generic_website(website):
            website = ""
        if email and is_placeholder_email(email):
            email = ""
        if website:
            w = website.replace("https://", "").replace("http://", "").replace("www.", "")
            dom = w.split("/")[0].split(":")[0].strip()
            if dom:
                return dom
        if email and "@" in email:
            dom = email.split("@", 1)[1].strip()
            if dom and dom not in FREE_EMAIL_DOMAINS:
                return dom
        return ""

    @classmethod
    def extract_blocking_keys(
        cls,
        record: Dict[str, Any],
        config: BlockingConfig,
        describe_meta: Optional[Dict[str, Any]] = None,
        selected_fields: Optional[List[str]] = None,
        _detailed: Optional[Dict[str, Any]] = None,
    ) -> List[str]:
        keys: List[str] = []
        strats = config.strategies

        detailed = _detailed if _detailed is not None else extract_business_fields_detailed(
            record, describe_meta=describe_meta, selected_fields=selected_fields
        )
        pre = detailed.get("_pre")
        b_name, _ = detailed["name"]
        b_company, _ = detailed.get("company", ("", None))
        b_phone, _ = detailed["phone"]
        b_email, _ = detailed["email"]
        b_website, _ = detailed["website"]
        b_texts = detailed["secondary_texts"]

        # Finding D-1: placeholder/junk values must never generate a blocking key. Otherwise every
        # record with "0000000000" or "noreply@acme.com" lands in one block and gets scored together.
        if b_phone and is_placeholder_phone(b_phone):
            b_phone = ""
        if b_email and is_placeholder_email(b_email):
            b_email = ""
        if b_website and is_generic_website(b_website):
            b_website = ""

        email = b_email if ("EMAIL" in strats or "DOMAIN" in strats or "COMPOSITE" in strats) else ""
        phone = b_phone if ("PHONE" in strats or "COMPOSITE" in strats) else ""
        name = b_name if ("NAME" in strats or "COMPOSITE" in strats) else ""
        company = (b_company or b_name or "") if ("COMPANY" in strats or "COMPOSITE" in strats) else ""
        company = str(company).strip()

        # 1. Exact normalized email block + corporate domain / initial alias blocks (never public domains alone)
        if "EMAIL" in strats and email:
            keys.append(f"email:{email}")
            if "@" in email:
                local_e, dom_e = email.split("@", 1)
                local_clean = local_e.split("+", 1)[0].translate(_EMAIL_SEP_TRANS)
                if len(local_clean) >= 3:
                    # Allow same-domain fuzzy local-part candidates to meet in blocking
                    keys.append(f"edom_l1:{dom_e}:{local_clean[:2]}")
                    if dom_e not in FREE_EMAIL_DOMAINS:
                        keys.append(f"edom_last:{dom_e}:{local_clean[-3:]}")

        # 2. Normalized phone block (E.164 or 10-digit tail)
        phone_tail = ""
        if phone and ("PHONE" in strats or "COMPOSITE" in strats):
            digits = pre[5] if pre is not None else PhoneNormalizer.clean_digits(phone)
            if len(digits) >= 7:
                phone_tail = digits[-10:] if len(digits) >= 10 else digits
                if "PHONE" in strats:
                    keys.append(f"phone:{phone_tail}")

        # If no standard name/phone/email/company exist (or user selected specific custom/address/numeric fields), block on text/numeric/date/reference values
        if (selected_fields or not any((email, phone_tail, name, company))) and b_texts:
            for fk, fv in sorted(b_texts.items()):
                if fk.lower() in ("status",):
                    continue
                norm = ALNUM_RE.sub("", fv.lower())
                if len(norm) >= 3 or (selected_fields and len(norm) >= 1) or (not any((email, phone_tail, name, company)) and len(norm) >= 1 and fk.lower().endswith("__c")):
                    keys.append(f"btext:{fk.lower()}:{norm[:12]}")
                    if not selected_fields and not fk.lower().endswith("__c"):
                        break

        # 3. Domain block (Website or non-free corporate Email domain)
        domain = ""
        if "DOMAIN" in strats or "COMPANY" in strats or "COMPOSITE" in strats:
            if pre is not None and email == b_email:
                domain = pre[9]
            else:
                if b_website:
                    w = b_website.lower().replace("https://", "").replace("http://", "").replace("www.", "")
                    dom = w.split("/")[0].split(":")[0].strip()
                    if dom:
                        domain = dom
                if not domain and email and "@" in email:
                    dom = email.split("@", 1)[1].strip()
                    if dom and dom not in FREE_EMAIL_DOMAINS:
                        domain = dom
            if "DOMAIN" in strats and domain:
                keys.append(f"dom:{domain}")

        # 4. Name-based blocks (alnum prefix, non-stop tokens, phonetic metaphone)
        name_stem = (pre[0] if (pre is not None and name == b_name) else NameStemmer.strip_legal_and_geo(name)) if name else ""
        if "NAME" in strats and name_stem:
            compact = ALNUM_RE.sub("", name_stem)
            if len(compact) >= 3:
                keys.append(f"npfx:{compact[:8]}")
            tokens = [t for t in name_stem.split() if len(t) >= 3 and t not in STOP_TOKENS]
            if not tokens:
                tokens = [t for t in name_stem.split() if len(t) >= 2]
            for tok in tokens[:2]:
                keys.append(f"ntok:{tok}")
            if config.enable_phonetic and tokens:
                try:
                    if len(tokens) >= 2:
                        m1 = _metaphone_cached(tokens[0])
                        m2 = _metaphone_cached(tokens[-1])
                        if m1 and m2:
                            keys.append(f"nmeta:{m1[:3]}_{m2[:4]}")
                        elif m1 and len(m1) >= 2:
                            keys.append(f"nmeta:{m1[:4]}")
                    else:
                        meta = _metaphone_cached(tokens[0])
                        if meta and len(meta) >= 2:
                            keys.append(f"nmeta:{meta[:4]}")
                except Exception:
                    pass

        # 5. Company-based blocks (skip redundant keys if Company == Name)
        comp_stem = (pre[4] if (pre is not None and company == b_company) else NameStemmer.strip_legal_and_geo(company)) if company else ""
        if "COMPANY" in strats and comp_stem:
            if comp_stem != name_stem or "NAME" not in strats:
                comp_compact = ALNUM_RE.sub("", comp_stem)
                if len(comp_compact) >= 3:
                    keys.append(f"cpfx:{comp_compact[:8]}")
                comp_tokens = [t for t in comp_stem.split() if len(t) >= 3 and t not in STOP_TOKENS]
                for tok in comp_tokens[:2]:
                    keys.append(f"ctok:{tok}")
            if domain:
                keys.append(f"cdom:{domain}")

        # 6. Composite blocks (anchor on strong multi-attribute signals)
        if "COMPOSITE" in strats:
            first_tok = ""
            if name_stem:
                parts = [p for p in name_stem.split() if len(p) >= 2]
                if parts:
                    first_tok = parts[0]
            if first_tok and phone_tail:
                keys.append(f"comp_np:{first_tok[:4]}_{phone_tail[-4:]}")
            if first_tok and domain:
                keys.append(f"comp_nd:{first_tok[:4]}_{domain}")
            city = str(b_texts.get("BillingCity") or b_texts.get("City") or b_texts.get("MailingCity") or "").strip().lower()
            if first_tok and city:
                keys.append(f"comp_nc:{first_tok[:5]}_{city[:5]}")

        # Preserve order while deduplicating per-record keys
        return list(dict.fromkeys(keys))

    @classmethod
    def generate_candidates(
        cls,
        records: List[Dict[str, Any]],
        config: Optional[BlockingConfig] = None,
        describe_meta: Optional[Dict[str, Any]] = None,
        selected_fields: Optional[List[str]] = None,
    ) -> Tuple[List[Tuple[int, int]], Dict[str, Any]]:
        """
        Generates deduplicated (i, j) index pairs with i < j and bounded block sizes.
        Returns (candidate_pairs, stats_dict).
        """
        cfg = config or BlockingConfig()
        buckets: Dict[str, List[int]] = defaultdict(list)

        for idx, rec in enumerate(records):
            for bkey in cls.extract_blocking_keys(
                rec, cfg, describe_meta=describe_meta, selected_fields=selected_fields
            ):
                buckets[bkey].append(idx)

        candidate_pairs: Set[Tuple[int, int]] = set()
        capped_buckets = 0

        for bkey, indices in buckets.items():
            size = len(indices)
            if size < 2:
                continue
            if size > cfg.max_block_size:
                # Sort mega-bucket by stripped normalized name/company so near-identical entities become adjacent
                capped_buckets += 1
                sorted_indices = sorted(
                    indices,
                    key=lambda idx: NameStemmer.strip_legal_and_geo(
                        cls._extract_name(records[idx]) or cls._extract_company(records[idx])
                    ),
                )
                window = min(cfg.mega_block_window, cfg.max_block_size)
                for a in range(size):
                    i = sorted_indices[a]
                    limit_b = min(size, a + window)
                    for b in range(a + 1, limit_b):
                        j = sorted_indices[b]
                        pair = (i, j) if i < j else (j, i)
                        candidate_pairs.add(pair)
                continue

            for a in range(size):
                i = indices[a]
                for b in range(a + 1, size):
                    j = indices[b]
                    pair = (i, j) if i < j else (j, i)
                    candidate_pairs.add(pair)

        sorted_pairs = sorted(candidate_pairs)
        stats = {
            "totalRecords": len(records),
            "totalBlocks": len(buckets),
            "cappedMegaBlocks": capped_buckets,
            "candidatePairsCount": len(sorted_pairs),
            "strategies": sorted(cfg.strategies),
            "maxBlockSize": cfg.max_block_size,
        }
        return sorted_pairs, stats
