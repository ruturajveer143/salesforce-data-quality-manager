package com.salesforce.dataquality.repository;

import com.salesforce.dataquality.model.entity.AuditEntry;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Modifying;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;
import org.springframework.stereotype.Repository;

import java.time.Instant;
import java.util.List;

@Repository
public interface AuditEntryRepository extends JpaRepository<AuditEntry, String> {

    List<AuditEntry> findBySObjectTypeOrderByTimestampDesc(String sObjectType);

    List<AuditEntry> findAllByOrderByTimestampDesc();

    @Modifying
    @Query("DELETE FROM AuditEntry a WHERE a.timestamp < :cutoff")
    int deleteByTimestampBefore(@Param("cutoff") Instant cutoff);
}
