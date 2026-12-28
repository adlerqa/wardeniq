# Jira integration

## Connect Jira

Set your Atlassian Cloud base URL, email and API token in **Settings → Jira &
Confluence**. The same token is used to pull Confluence pages into a feature.

## Link features to Jira tickets

1. When you create a project, pick its **Jira project**.
2. When you create a feature, pick the Jira ticket (Epic) it implements. Each Epic can be
   linked to only one feature.

The feature then carries the Jira key. Any pull request whose branch name or title
contains that key (for example `ABC-123`) is linked to the feature automatically, and
counts toward its coverage. PRs without a key are matched by content instead.

## Generate test cases from a Jira epic

wardenIQ can read an epic's tickets (stories, tasks, bugs and their sub-tasks) and use them
as the source for test cases, on its own or next to uploaded documents.

1. In **Settings**, connect Jira, and link the wardenIQ project to its Jira project.
2. On the **New feature** page pick the **Jira tickets** card under "Where should the tests
   come from?". A list of the project's epics and tickets appears. Tick an **epic** to read it with everything under it, or tick single
   stories, tasks and bugs (ticking an epic ticks all its tickets; untick any to leave it
   out). Use the filter box to find a ticket. Tick **Include ticket comments** if the
   discussion matters; it is off by default because comments can hold customer data.
3. Generate as usual. Each picked ticket's description and acceptance criteria are read,
   plus its status, labels, linked issues and sub-tasks.

**Advanced: link this feature to a Jira epic** links PRs to the feature (one epic, one
feature). When an epic is linked there, the ticket list shows only that epic and its tickets;
leave it empty to pick from any epic, including one that already has a feature, or from
several epics.

To pick up ticket changes later, open the feature, choose **New version**, and pick the
**Jira tickets** card. The picker starts from the tickets the last version was read from; change the
ticks to add or drop tickets. The existing version diff keeps the cases that still apply and retires the rest.

### Refresh tickets

When tickets are added to the epic, or a ticket's text changes, use **Refresh tickets** next
to the feature's Jira ticket links (only on the latest version of a feature read from Jira):

1. wardenIQ reads the same tickets again (an epic with everything under it now) and lists the
   tickets that are new, changed or no longer in Jira. Only the summary, description,
   acceptance criteria and (if the version read them) comments count: a new status,
   priority, label or link is not a change. Nothing is made yet, but the epic's tickets are
   stored again, so PRs that name a new ticket link to the feature from now on.
2. **Make the next version** builds the next version from the tickets as they are now. The
   version's documents, Confluence pages and Figma design are kept as they were, and the
   generation size and focus of the last run are reused. As with New version, the cases that
   still apply are carried and the new tickets get cases of their own.
3. When generation finishes, automation coverage and the code review run as after any
   generation, and the ticket branch and PR check runs too, so the new tickets' branches and
   PRs are judged against the new cases.

From a script: `POST /api/features/{id}/refresh-tickets` with `{"dry_run": true}` returns
`changes` (`added`, `changed`, `removed`, `unchanged`); `{"dry_run": false}` also returns
the new version's `feature_id`, `version` and generation `job_id` when something changed.

Good to know:

- wardenIQ calls Jira from where it runs (an outbound HTTPS request with your saved
  credentials). Jira never has to reach wardenIQ, so this works on a local install.
- Tickets have to belong to the Jira project linked to the wardenIQ project, and at most 100
  can be picked at once (an epic counts as one). The list shows the 300 most recently updated.
- At most 500 tickets are read per epic; the job says so when the limit is hit.
- Very short tickets give little to work from. If everything under the epic adds up to
  under 200 characters, the job stops and asks for more detail or a document.
- Tickets describe behaviour, not endpoints, so wardenIQ never asks the model for an API when
  the tickets are the only source: no endpoints, routes or status codes are made up, and edge
  cases come only from limits the tickets state. An endpoint written out in a ticket (for
  example `POST /v1/orders`) is used as it is.
- When the project's code has been indexed (any Mind Map run builds the index), API tests
  are written for the endpoints the code declares for these tickets. For each ticket,
  wardenIQ finds its pull requests (the ticket key in the PR title or branch) and takes the
  endpoints declared in the files they changed, plus endpoints whose handler calls a function
  defined there. A ticket whose PRs changed only the app's screens gets no endpoint. A ticket
  with no PR yet gets one only when an endpoint is among the closest matches to its text,
  calls code similar to it, and shares a rare word with it. Endpoints are read from Express,
  Koa, Gin, FastAPI, Flask, NestJS, Spring and Go route declarations and from Firebase HTTP
  and callable functions (also with `.region()` / `.runWith()`). Files are matched as a whole:
  a PR that touched one handler in a file with many counts for all of them. Each API test is checked against its endpoint's handler code, which
  is where its fields and status codes come from. The job result lists the endpoints under
  `code_apis`, with the ticket each serves and why. At most 12 are used
  (`TESTGEN_CODE_API_LIMIT`). Add a document with an API spec to choose them yourself.
- The scope lines, business rules and acceptance criteria in the tickets are the checklist.
  Every case saved shows the ticket and the line it tests. These are dropped:
  - a case whose steps do not say what to expect (a last step with no real expected result),
  - a case that repeats another (the same steps, or the same line tested twice without
    stating any number or message the other lacks), keeping the one with the most concrete steps,
  - a case that matches no ticket line.

  A line counts as tested only by a case that states its numbers and quoted messages, so
  "free delivery at £50.00 or more" is not covered by a case about £49.99. A line with no
  numbers must also share at least half its key words with the case, so "exactly one order" does
  not stand in for "no second order after refresh or Back". A line without a
  test gets one written from that line alone; if that test is refused (it adds a number the
  line lacks, leaves one out, or repeats another case) it is asked for once more with the
  reason. When the run ends, the New feature page shows how many ticket lines have a test, per
  ticket, and quotes the lines that still have none. Steps are shared with
  other cases only when they are word for word the same. Tickets with no such sections are
  read by their description list, then by sentence, so short tickets give fewer lines to check.
- If the ticket text goes to a hosted model, it leaves your machine like any other source.
- Acceptance criteria are read from a custom field named "Acceptance Criteria", or from an
  "Acceptance Criteria" heading in the description.

## Post coverage back to Jira

On a feature that has a Jira key, **Sync to Jira** adds a comment to the issue with the
feature's test-case count, code coverage %, automation %, the number of mapped PRs, and
links to the PRs that are still open. It does not post the test cases themselves.

## Trigger from Jira (webhook)

wardenIQ exposes an inbound webhook so Jira can create a feature from an issue:

```
POST /api/integrations/jira/webhook
X-Webhook-Token: <WEBHOOK_SECRET>
```

The token must be sent in the `X-Webhook-Token` header. A `?token=` query parameter is
not accepted (query strings end up in proxy and access logs). If `WEBHOOK_SECRET` is not
set, the endpoint refuses every request.

In **Jira Automation** → *When issue created/transitioned* → *Send web request*, send
the issue payload to that URL with the header above. wardenIQ creates a feature from the
issue (key → feature key, summary → name, description → requirement text; Cloud ADF
descriptions supported) in the default project and starts test generation from that
text. An issue whose key is already linked to another feature is rejected.

---
