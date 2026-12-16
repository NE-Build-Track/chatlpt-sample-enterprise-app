# Company sign-in: who gets in, and what they see

Written by `scripts/verify_access.py`. Nothing was paid: it asks no question and draws no picture.

**31 of 31 checks passed.**

| | |
| --- | --- |
| When | 2026-12-16 10:27 UTC |
| ChatLPT | 0.1.0 at http://localhost:3350 |
| Issuer | http://localhost:8290/realms/chatlpt |
| This repository | 7324139 |
| builder-core | 0.3.0rc3.dev86+gc180610f |
| Note | deploy/compose.yaml with deploy/keycloak/compose.yaml (Keycloak 26.8.1), compose project chatlpt-iss33, services chatlpt and keycloak only: no signer, clearinghouse or discovery, so nothing could be paid. Rebased onto ISS-34 (4b02ee7), with the security fixes of plan 13 step 4 |

| Area | Check | Expected | Got | Result |
| --- | --- | --- | --- | --- |
| Not signed in | The model and its prices | 401 | 401 | pass |
| Not signed in | Conversations | 401 | 401 | pass |
| Not signed in | MCP with no token | 401 | 401 | pass |
| Default enrollment is off | Ways in that the login page is told of | company | company | pass |
| Default enrollment is off | Sign up with a password | 404 | 404 | pass |
| Default enrollment is off | Sign in with a password | 404 | 404 | pass |
| Default enrollment is off | Sign in with google | 404 | 404 | pass |
| Default enrollment is off | Sign in with github | 404 | 404 | pass |
| Default enrollment is off | The issuer's password grant | unauthorized_client | unauthorized_client | pass |
| alice, of this company | Website sign-in ends at | / | / | pass |
| alice, of this company | Is an admin by signing in | False | False | pass |
| alice, of this company | Sees the chat app blueclaw/chat/qwen3.8-27b with its price per million (0.5 in, 3 out) | True | True | pass |
| alice, of this company | Sees what she was charged this month, on the website and over MCP | True | True | pass |
| alice, of this company | Her jobs page, and its picture form | 200, 200 | 200, 200 | pass |
| alice, of this company | Fields that name a network cost, on the website and over MCP | (nothing) | (nothing) | pass |
| alice, of this company | MCP tools | chatlpt_ask, chatlpt_conversations, chatlpt_usage | chatlpt_ask, chatlpt_conversations, chatlpt_usage | pass |
| alice, of this company | Admin page | 403 | 403 | pass |
| alice, of this company | An ID token used as an MCP token | 401 | 401 | pass |
| bob, of this company | Website sign-in ends at | / | / | pass |
| bob, of this company | Is another user than alice | True | True | pass |
| alice, of this company | The conversation she began on the website is hers over MCP | True | True | pass |
| alice, of this company | Reads it on the website | 200 | 200 | pass |
| bob, of this company | Reads alice's conversation | 404 | 404 | pass |
| bob, of this company | Deletes alice's conversation | 404 | 404 | pass |
| bob, of this company | Finds it in his own list, on the website or over MCP | False | False | pass |
| dave, of another company | Website sign-in ends at | /login?error=wrong_company | /login?error=wrong_company | pass |
| dave, of another company | A session | 401 | 401 | pass |
| dave, of another company | The model and its prices | 401 | 401 | pass |
| dave, of another company | Conversations | 401 | 401 | pass |
| dave, of another company | Jobs | 401 | 401 | pass |
| dave, of another company | MCP, with a good token from the issuer | 403 | 403 | pass |
