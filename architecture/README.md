# Architecture diagrams

Diagrams of the ESG Intelligence Platform. The current diagram is
**`ESG Intelligence Platform-Architecture-v3.drawio.xml`**. The other files describe the first version of the system
(Bedrock Agent + Step Functions) and are kept for reference only.

The written architecture, with flows, design decisions and limits, is in
[`../esg-reporting-poc/docs/ARCHITECTURE.md`](../esg-reporting-poc/docs/ARCHITECTURE.md). Deployment is in
[`../esg-reporting-poc/docs/DEPLOY_PLATFORM.md`](../esg-reporting-poc/docs/DEPLOY_PLATFORM.md).

---

## Current diagram (v3)

**File:** `ESG Intelligence Platform-Architecture-v3.drawio.xml` (2 pages, AWS 2026 `aws4` icon set)
**Open:** in draw.io / diagrams.net, *File > Open from > Device*. Choose the page at the bottom.

### Page 1: Platform architecture

| Area | What is shown | CDK stack |
|---|---|---|
| Web and identity | Amplify Hosting (built from GitHub `main-agentcore`), Cognito hosted UI with PKCE and the groups `master-administrator`, `admin`, `viewer` | EsgPlatformStack |
| API | API Gateway HTTP API with the Cognito JWT authorizer, Lambda `esg-platform-api`, DynamoDB (chat jobs, conversations, usage, strategy memory), Secrets Manager (PII token key), EventBridge (daily regulatory scan), IAM | EsgPlatformStack |
| Agentic layer | AgentCore Runtime `esg_orchestrator` (outer orchestrator, 20 tools), AgentCore Memory (chat context, 14 days), Bedrock models (Sonnet 4.5 / Haiku 4.5) with the PII guardrail, Knowledge Base on S3 Vectors | EsgPlatformStack, EsgFoundationStack |
| Pipelines | Step Functions report pipeline, GHG inventory and data sync; 6 report Lambdas; Glue Scope 1/2/3 ETL and aggregation; Glue extract with data contracts | EsgFoundationStack, EsgDataStack |
| Data lake | S3 raw / curated / aggregated, Athena views (`activity_effective`, `esg_metric_effective`, `ghg_ledger`), Glue Data Catalog, S3 output (reports, ledger, configs, policies) | EsgFoundationStack |
| VPC | RDS PostgreSQL 16 (schema `esg`, source of record), Lambdas `esg-data-tools` (read-only, for the agent), `esg-rds-seed`, `esg-data-adjust` (writes approved corrections only), Glue JDBC connection, VPC endpoints. Isolated subnets, no internet | EsgNetworkStack, EsgDatabaseStack, EsgDataStack |
| Observability | CloudWatch Logs (14 days), X-Ray traces | all |

### Page 2: Data and governance flows

| Lane | Flow |
|---|---|
| A · Source to ledger | RDS → data sync (3 tables in parallel, waits when Glue is busy) → Glue extract with contract checks → S3 raw → Athena views → Data Hub API → agent and web app. A failed contract check never overwrites good data. |
| B · Corrections | Admin A opens a data alert and submits a correction → request stored in S3 → admin B or a master approves (never the maker) → `esg-data-adjust` writes `esg.data_adjustment` → sync of that table → the views apply the correction and the alert clears. The source rows are not changed. |
| C · Masking policy | Admin saves a draft and tests it → master publishes → `masking-policy/live.json` → AgentCore Runtime and platform API (60-second cache) → masked prompt → Bedrock guardrail as a second layer. Built-in detectors cannot be switched off; the guardrail is set in CDK. |
| D · Roles | What `master-administrator`, `admin` and `viewer` may do, the guards (no changes to your own account, the last active master is protected) and what is audited. |

### Edge colours

| Colour | Meaning |
|---|---|
| Dark (`#232F3E`) | Request path: browser → API → Lambda |
| Teal (`#01A88D`) | AI: AgentCore Runtime with Bedrock models, Knowledge Base, Memory and pipelines |
| Green (`#3F8624`) | Data ingestion and writes to S3 |
| Thick green | Database access inside the VPC |
| Red dashed (`#DD344C`) | Identity and secrets |
| Pink dashed (`#E7157B`) | Asynchronous or event-driven (EventBridge schedule, correction writer) |

---

## Conventions for editing

Diagrams follow the steering file `aws-drawio-architecture-style` (Kiro steering):

- Source format is `.drawio.xml` (`<mxfile>`, multi-page allowed). Export PNG only when it is needed.
- Icons: `shape=mxgraph.aws4.resourceIcon;resIcon=mxgraph.aws4.<name>`, with names from the official `aws4` catalog only.
  A name outside the catalog renders as an empty box.
- Containers: `group_aws_cloud_alt` (AWS Cloud), `group_region`, `group_vpc2`, `group_security_group` (subnets),
  `group_aws_step_functions_workflow`.
- Icon colours by category: compute `#ED7100`, storage `#3F8624`, database `#3334B9`, integration and management
  `#E7157B`, networking and analytics `#8C4FFF`, security and front-end `#DD344C`, AI `#01A88D`.
- Icons are 48×48 with small labels (9 px). Keep nodes close and the canvas tight, and put a legend under it.

Icons used in v3: `amplify`, `cognito`, `api_gateway`, `lambda`, `dynamodb`, `eventbridge`, `secrets_manager`,
`identity_and_access_management`, `bedrock_agentcore`, `bedrock`, `step_functions`, `glue`, `athena`, `s3`, `rds`,
`vpc_privatelink`, `cloudwatch_2`, `xray`, plus the `users` actor. GitHub is a plain box (not an AWS service).
Guardrail, Knowledge Base and Memory have no separate icon in the catalog. They use the `bedrock` or
`bedrock_agentcore` icon with a label.

When the system changes, update the diagram together with `docs/ARCHITECTURE.md`.

---

## Earlier diagrams (first version, for reference)

These show the system before the AgentCore release: a Bedrock Agent instead of the AgentCore orchestrator, no sign-in
or roles, and no group data, Data Hub or corrections. Do not use them to describe the current platform.

| File | Content |
|---|---|
| `ESG Bedrock Reporting-ESG Reporting Architecture.drawio.xml` / `.png` | Full system, first version |
| `ESG Bedrock Reporting-Service overview.drawio.xml` / `.drawio.png`, `ESG Bedrock Reporting-service-overview-v2.drawio.png` | Service layers, first version |
| `ESG_Service_Overview__Topology___Draw_io_XML_2026_06_02T03_06_53.xml` | Service topology, first version |
| `ESG Bedrock Reporting-Data Flow Process Business.drawio.xml` / `.drawio.png`, `ESG Bedrock Reporting-Data-flow-v2.png` | Business data flow, first version |
| `ESG Reporting.drawio.png` | Overview image, first version |
| `stepfunctions_graph.png`, `stepfunctions_graph_v2.png` | Report state machine graph (the report pipeline itself still exists; the outer orchestration is now AgentCore) |

---

Maintained by Tokaicom Mitra Indonesia.
