# Clausea for Claude Code

Finds the vendors your codebase uses and reviews their privacy policies, terms and DPAs, with a quote behind each finding.

## Install

```
/plugin marketplace add lvndry/clausea
/plugin install clausea@clausea
```

## Use

```
/clausea:vendor-review
/clausea:vendor-review stripe.com
```

The first command scans the project and writes `vendor-inventory.md`. The second reviews one vendor.

Only vendor domains are sent to Clausea. Your code stays in your Claude Code session.

## MCP server

The plugin connects to `https://api.clausea.co/mcp`, which any MCP client can use without an account. It only reads analysis Clausea has already published.

| Tool | Returns |
| --- | --- |
| `check_vendors` | Which domains are covered, with grade and summary |
| `get_vendor_report` | Concerns, findings by topic and source documents for one vendor |
| `get_evidence` | Facts and verbatim quotes from one policy document |

Set `CLAUSEA_MCP_URL=http://localhost:8000/mcp` to use a local backend.

## Limits

- It cannot start an analysis. Vendors that Clausea has not analyzed are listed for manual review.
- It does not report policy changes over time.
- Results are automated and are not legal advice.
