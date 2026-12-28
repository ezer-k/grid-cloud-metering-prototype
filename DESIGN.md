# Metering

Each event has a prefixed UUIDv7, UTC timestamp, site, node, customer and subject. Content, resource metrics and metadata occupy separate JSONB columns. Database triggers reject changes to recorded events.

The event ID is the sole delivery deduplication key; callers reuse it when retrying an insert. Automatic retries and durable pending events are not implemented. Failed inference and function runs record elapsed work. Inference and function start events are committed before execution and share a subject ID with their terminal events. An unmatched start indicates a running workload or an unknown outcome. A simulated lease closes on release or interruption. Pricing is outside the metering layer.

Inference terminal events distinguish startup, request and shutdown wall time. CPU and energy remain whole-run totals; a failed startup has zero inference time.

## Energy estimate

The model uses a 15 W baseline, 25 W per busy CPU core and 40% cooling overhead. Energy is modeled, not measured. Each job includes the node baseline; summing overlapping jobs overcounts it.

A pod lease represents reserved time, and its usage is simulated.

Schema setup is explicit and serialized; normal commands do not execute DDL. No automatic migrations rewrite past events.

The local site executes workloads, measures usage and records events. Aggregation and reporting belong to the central analytics layer.
