# Direct local workspace

The loopback server opens the mission workspace without a token entry page by default. A fresh database receives a local expert; an existing single-expert database retains that expert and their company access. The internal bearer session is obtained from a same-origin POST on the loopback server and stays in browser memory. The server checks the peer address, Host, Origin, Fetch Metadata and custom header before returning it.

This mode assumes a trusted single-user workstation. It does not authenticate the operating-system user and must not be exposed through a reverse proxy, shared network or remote desktop service with untrusted users. If several experts exist, automatic access is disabled unless the local operator sets `COMPTAFLOW_LOCAL_EXPERT_TOKEN` to the intended expert's existing valid session. The server never guesses which expert to select.

Use `serve --require-token` for manual access; `/?login=1` explicitly opens the manual login view. Existing API scope, encrypted storage and exact human approvals remain unchanged. On a shared machine, use manual access and do not enable automatic access.

Regression coverage verifies local bootstrap, forbidden origin/Host/remote peer, no ambiguous expert selection, and preservation of existing company scope. The browser acceptance runner verifies that the ordinary route opens the mission without filling a token while retaining the explicit manual-login tests.
