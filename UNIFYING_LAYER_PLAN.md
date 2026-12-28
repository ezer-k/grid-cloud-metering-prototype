# Future plan: unifying layer

## Proposed architecture

![Proposed unifying layer architecture](docs/unifying-layer.svg)

Each site remains autonomous. The central layer collects events without participating in workload execution. Site names are illustrative; this architecture is proposed, not implemented.

## Why Debezium fits our design particularly well

We already have an append-only PostgreSQL ledger. That makes CDC remarkably simple.

- No application-level Kafka producer.
- No dual-write consistency problem.
- No polling PostgreSQL.
- No dependency on central infrastructure during inference, provided the local database remains available and has sufficient WAL retention capacity.
- No business logic inside the ingestion pipeline.

The local executor doesn't even need to know that Kafka or Snowflake exists.

## Responsibility of each layer

| Component | Responsibility |
|---|---|
| PostgreSQL | Durable local source of truth |
| Debezium | Capture committed events from the WAL |
| Kafka | Buffer, transport and replay events |
| Snowpipe Streaming | Continuous ingestion into Snowflake via the Kafka sink connector |
| Snowflake | Global aggregation, reconciliation and analytics |

The original event ID is preserved throughout the pipeline and serves as the deduplication key in the unified ledger. Standard Snowflake tables do not enforce unique keys. Retain raw arrivals and expose a deduplicated view using `QUALIFY ROW_NUMBER() OVER (PARTITION BY id ORDER BY ingested_at, ingestion_sequence) = 1` (with arrival metadata supplied by the ingestion path), or use a serialized MERGE with a deduplicated source. Conflicting payloads for the same ID must be flagged, not silently discarded.

## Alternative: periodic batch ingestion

![Proposed batch ingestion architecture](docs/batch-ingestion.svg)

If near-real-time visibility is not required, omit both Debezium and Kafka. Periodically extract committed PostgreSQL events by timestamp windows, write Parquet files to object storage, and load them into Snowflake using COPY INTO. The same local data model, event IDs, deduplication and reconciliation apply. Batch intervals determine normal freshness (for example, five minutes or one hour).

For batch loads, populate `ingested_at` from `METADATA$START_SCAN_TIME` and retain `METADATA$FILENAME` and `METADATA$FILE_ROW_NUMBER` during `COPY INTO`. File row numbers are only unique within a file; use the filename and row number together as a deterministic tie-breaker (or derive `ingestion_sequence` from both). Streaming likewise needs stable arrival metadata, such as Kafka partition and offset. The deduplicated view must use the appropriate tie-breakers for its ingestion path.

At production scale, timestamp-window extraction benefits from a PostgreSQL index on `created` (for example, `CREATE INDEX events_created ON events (created);`). The existing composite indexes do not lead with `created`; no additional index is necessary at demo scale.

A timestamp watermark alone can miss transactions that commit late. Use overlapping extraction windows, deduplicate by event ID, and periodically reconcile and re-extract historical windows. Advance the watermark only after durable batch delivery. Start and terminal events may arrive in different batches; allow for active workloads and ingestion delays before flagging unmatched starts. Neither ingestion architecture is implemented in this prototype.

## Continuous dataset reconciliation

Independently compare PostgreSQL and Snowflake per site and settled UTC time window: row counts, distinct IDs and checksums of sorted IDs and canonically serialized event contents. Investigate mismatches using the actual datasets; replay missing records using their original IDs. Recheck late arrivals. Pipeline health is not proof of dataset integrity. This is a proposed safety net, not implemented.
