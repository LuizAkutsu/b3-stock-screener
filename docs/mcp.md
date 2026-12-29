# MCP server: design notes

## The three roles

- **Host**: the application the person uses, such as Claude Code. It owns the model and asks for consent.
- **Client**: the connection the host opens to one server.
- **Server**: this code. It publishes capabilities and knows nothing about the model.

## The three primitives

| Primitive | Who decides to use it | Here |
|---|---|---|
| Tool | the model | `search_assets`, `screen_assets`, `compare_assets` |
| Resource | the application | `b3://metrics` |
| Prompt | the person | `company_review` |

## Decisions

1. **Metrics, not SQL.** A text-to-SQL tool is flexible, but the model could join wrongly and still sound right. A closed
   list of metrics keeps one definition per number, the one tested in dbt.
2. **Three tools, not thirty.** Every tool description takes context and is one more way to choose wrongly.
3. **Losses are not cheap.** `p_l <= 10` would match every company with losses. Without an explicit minimum the server
   drops negative multiples and says so in `notes`.
4. **Errors are part of the interface.** `ToolError` messages reach the model, so they say how to fix the call. Any other
   exception reaches it without details.
5. **Same code, two transports.** stdio for a local client, Streamable HTTP for the network. Specification 2026-07-28 made
   the protocol stateless; this server keeps no session, so nothing had to be adapted.

## Limits

- The HTTP mode has no authentication and listens on 127.0.0.1 only. Do not expose it as is.
- Tests cover the server, not the model. Whether a model picks the right tool is what the evaluation set (phase 3b) is for.
- Daily closes, not real-time quotes. Not investment advice.
