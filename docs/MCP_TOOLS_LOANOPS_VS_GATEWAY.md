# MCP tools: LoanOps vs Plaisse MCP Gateway

**Date:** 2026-11-26  
**Scope:** What an MCP *tool* is, how discovery works, and how a live API call is made.  
**Out of scope:** Auth, identity, Cedar, OBO, JWT — LoanOps did not invest there. For that half, see [PLAISSE_MCP_GATEWAY_VS_LOANOPS.md](./PLAISSE_MCP_GATEWAY_VS_LOANOPS.md).

**Sources:** LoanOps code (`LoanOps.McpServer`, `LoanOps.ApiIndex`, `LoanOps.Sse`); Plaisse repo `plaissemcpgateway` (`products/*/catalog`, AgentCore docs) as of `main` @ `fbf2b8a`.

---

## One sentence each

| Side | What an MCP tool is |
|------|---------------------|
| **LoanOps** | A small set of **meta-tools**: search the catalog, then call one known operation. |
| **Plaisse MCP Gateway** | **One tool per allowlisted OpenAPI operation.** The model picks from that list and calls it. |

Same protocol (MCP Streamable HTTP, `tools/list` / `tools/call`). Different tool model.

---

## Where the MCP endpoint lives

| | LoanOps | Plaisse MCP Gateway |
|--|---------|---------------------|
| Host | **Same app both places:** FastMCP in `packages/mcp_server`. Local = process on `:8001`. Deployed = **ECS Fargate** task `mcp-server` (not AgentCore). | AWS **Bedrock AgentCore Gateway** (managed; no custom MCP process) |
| URL shape | Local: `http://127.0.0.1:8001/mcp`. Deployed: internal ALB `https://…/mcp` (path `/mcp` → `:8001`); agent→MCP also `mcp-server.<app>.local:8001` via Cloud Map | `https://<gateway-id>.gateway.bedrock-agentcore.<region>.amazonaws.com/mcp` |
| Repo role | Implements + runs the MCP server (local or container) | Config only (OpenAPI + allowlist + Cedar); runtime is managed AWS |

Also on LoanOps: Agent API routes `GET/POST /mcp/tools*` on `:8000` are **custom JSON**, not MCP protocol. Cursor / Gemini use the real MCP path (`:8001/mcp` locally, ALB `/mcp` when deployed).

**Deploy note:** target AWS layout is ECS (`agent-api` :8000 + `mcp-server` :8001) behind an internal ALB — see `infra/terraform` and `docs/architecture/loanops-aws-auth.md`. That is still *your* MCP binary. It does **not** move onto Bedrock AgentCore.

---

## What `tools/list` returns

### LoanOps — small, stable menu

Typical names (role-dependent):

| Tool | Job |
|------|-----|
| `search_sse_apis` | Discover APIs by meaning + keywords (embeddings when ApiIndex is on) |
| `list_sse_apis` | List known operations for an app |
| `call_sse_api` | Execute one **known** GET |
| `search_docs` | Search SOP / policy docs |
| `search_capabilities` / other EAKG tools | Capability / app / code discovery |

Plaisse HTTP paths are **not** MCP tool names. They show up only as **results** of search/list, then as arguments to `call_sse_api`.

### Plaisse Gateway — menu of API operations

AgentCore registers each product as an **OpenAPI target**. Allowlisted GET operations become MCP tools (names like `{target}___{operationId}`).

Per-product config under `products/{app}/`:

| Path | Role |
|------|------|
| `openapi/v1.swagger.json` | OpenAPI snapshot registered as the target |
| `catalog/mcp-catalog.json` | Human **AllowList** of which GET ops become tools |
| `cedar/*.cedar` | Permission (out of scope here) |

Approx sizes checked on gateway `main` (catalog `enable` rows, not expanded tag matches):

| App | OpenAPI paths | Catalog enable entries |
|-----|---------------|------------------------|
| foreclosure | 15 | 11 |
| pennysaver | 154 | 143 |

So PennySaver is close to “dump almost all GET ops into `tools/list`.” Foreclosure is a tighter allowlist. Neither side uses embeddings for discovery.

---

## Discovery vs execution

```text
LoanOps
  tools/list  →  [search_sse_apis, list_sse_apis, call_sse_api, …]
  tools/call search_sse_apis({ query })     ← discovery (embed + keyword)
  tools/call call_sse_api({ operation, … }) ← execution (known GET only)

Plaisse MCP Gateway
  tools/list  →  [op1, op2, … opN]          ← discovery = read the full allowlist
  tools/call opK({ loanId, … })             ← execution = that OpenAPI op
```

| Step | LoanOps | Gateway |
|------|---------|---------|
| Find the right API | Dedicated search tool + ApiIndex | Model reads `tools/list` |
| Run the API | Generic `call_sse_api` | Named tool = that endpoint |
| Tool count as apps grow | Stays small | Grows with every allowlisted op |

---

## Does `search_sse_apis` use embeddings?

**Yes**, when `API_INDEX__ENABLED=true`.

1. Embed the question.
2. Vector search → shortlist apps, then operations.
3. Blend score: **0.7 meaning + 0.3 keyword**.
4. Return a shortlist (not the whole catalog). Confidence threshold ~0.35; below that, response says no confident match.

Fallback ladder if embed/store fails:

| Header | Mode |
|--------|------|
| `(vector index)` | Normal vector store + keyword |
| `(fallback: local vector sidecar)` | Sidecar file vectors + keyword |
| `(keyword search — embeddings unavailable)` | Keywords only |

Pipeline that builds those vectors: ApiIndex refresh (OpenAPI → catalog text → embed → pgvector). See [presentations/api-index-guide/LoanOps-ApiIndex-Guide.html](../presentations/api-index-guide/LoanOps-ApiIndex-Guide.html).

Gateway has **no** equivalent search tool and **no** embedding index for tool pick.

---

## Why the difference matters (tools only)

| Risk / cost | LoanOps design | Gateway design |
|-------------|----------------|----------------|
| Context size | Small `tools/list`; search returns a shortlist | Large `tools/list` as more apps onboard |
| Wrong-but-real endpoint | Search can still rank a bad known op; capability bind + catalog limit inventing | Model can pick a close-but-wrong op from the menu |
| Invented path | Harder: call must resolve to a known catalog op | Still possible to mis-parameterize; inventing a *new* tool name fails, but wrong pick among many is easy |
| Cross-app “what exists?” | ApiIndex + EAKG search tools | Not the gateway’s job; menu is per registered OpenAPI target |

Gateway’s strength is the other half (identity / Cedar / OBO). That is intentional and out of scope for this doc.

---

## Mental model

```text
OpenAPI (same starting material)
  ├─ Gateway → trim with AllowList → register as MCP tools → model picks from list
  └─ LoanOps → catalog + embed (ApiIndex) → search_* tools → call_sse_api
```

**LoanOps MCP tools = find + call.**  
**Gateway MCP tools = the APIs themselves.**

---

## Related

- **HTML / PDF:** [LoanOps-MCP-Tools-vs-Gateway.html](../presentations/mcp-tools-compare/LoanOps-MCP-Tools-vs-Gateway.html) · [LoanOps-MCP-Tools-vs-Gateway.pdf](../presentations/mcp-tools-compare/LoanOps-MCP-Tools-vs-Gateway.pdf)
- Broader product comparison (includes auth): [PLAISSE_MCP_GATEWAY_VS_LOANOPS.md](./PLAISSE_MCP_GATEWAY_VS_LOANOPS.md)
- LoanOps runtime flows: [FLOWS.md](./FLOWS.md) (F10 custom `/mcp/tools*`, F11 real `:8001/mcp`)
- Gateway architecture: `plaissemcpgateway` → `docs/AgentCore-Gateway-Final-Architecture.md`
