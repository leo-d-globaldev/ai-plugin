# Adapter: jira

Maps the operations of `../OPERATIONS.md` to Jira (Cloud or Data Center). Most outsourcing customers use Jira; the project's Jira belongs to the customer, so read only what the work needs and comment only when the person asks.

## Which connection

In this order, use the first that answers:

1. **Atlassian MCP connector** (claude.ai connector or the `atlassian` plugin; tools such as `getJiraIssue`, `searchJiraIssuesUsingJql`, `addCommentToJiraIssue`). Load with ToolSearch, query `jira issue comment` (`jira search jql` for a search). Not signed in → tell the person to sign in with `/mcp`.
2. **REST API** with the person's own token, only when the connector is not available and the customer allows API access: env vars `JIRA_BASE_URL`, `JIRA_EMAIL` and `JIRA_API_TOKEN` (Cloud) or `JIRA_PAT` (Data Center). Check with `[ -n "$JIRA_API_TOKEN" ]`; never print a token, write it to a file or ask for it in chat. Use it only in the `curl` header.

Neither → result `failed`: say which one to set up, and go on from the repo.

## Operations

| Operation | MCP | REST |
|---|---|---|
| `get-item` | `getJiraIssue(issueIdOrKey=<KEY>)` (pass the cloud id when the tool asks for it) | `GET $JIRA_BASE_URL/rest/api/3/issue/<KEY>?fields=*navigable&expand=names` (Data Center: `/rest/api/2/`); `names` maps `customfield_NNNNN` to field names, so the acceptance field is found by its name |
| `add-comment` | `addCommentToJiraIssue(issueIdOrKey=<KEY>, commentBody=<text>)` | `POST .../issue/<KEY>/comment` with body `{"body": ...}` (Cloud v3 wants Atlassian Document Format: one paragraph per line) |
| `search-items` | `searchJiraIssuesUsingJql(jql=<JQL>, fields=summary, status, issuetype, parent)` | Cloud: `GET $JIRA_BASE_URL/rest/api/3/search/jql?jql=<JQL>&fields=summary,status,issuetype,parent&maxResults=100`; Data Center: `GET .../rest/api/2/search` with the same `jql` and `fields=summary,status,issuetype,<Epic Link field>`. URL-encode the JQL (`curl -G --data-urlencode`) |

EPIC of a ticket: `parent` on Jira Cloud (when the parent's type is Epic); the custom field named `Epic Link` on Data Center.

## search-items: the JQL

One search per project, in key order, so that paging does not depend on the connection:

```
project = "PROJ" AND parent = "PROJ-100" AND status in ("Ready for QC") AND text ~ "claim status" AND key > "PROJ-57" ORDER BY key ASC
```

- Use only the filters that were given. EPIC: `parent = KEY` on Cloud, `"Epic Link" = KEY` on Data Center. A whole-project search has no other filter.
- **Pages:** leave out `key >` in the first call; then repeat with `key > "LAST KEY"` until a call returns no ticket. Do not trust the connector's page token or total: it has been reported to return neither, so a full first page looks like the whole result.
- **Values are data:** each value in double quotes. A key must match `[A-Z][A-Z0-9_]*-[0-9]+`, a project `[A-Z][A-Z0-9_]*`, else ask again. In a status put a backslash before `\` and `"`. In the words keep letters, digits and spaces, and turn everything else into a space.
- 400 (unknown status, unknown field) → result `failed` with Jira's message; do not drop the filter silently.

Not tried on a live Jira yet (written from Atlassian's API description, 2026-12-23): the first use on a project compares the total with the board.

Acceptance criteria: often a custom field (the name contains "Acceptance"); else a heading or list in the description. Jira Cloud returns the description as Atlassian Document Format: read the text of its paragraphs and list items.

## Result codes

- `not-found`: 404.
- `failed`: 401/403 (credential or permission), connector missing, network error.
