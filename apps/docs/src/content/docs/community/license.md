---
title: License
description: OpenGTM is AGPLv3. What that means for self-hosting and for offering it as a service.
sidebar:
  order: 3
---

OpenGTM is licensed under the
[GNU Affero General Public License v3.0](https://github.com/Alasemassel/GTM-os/blob/main/LICENSE).

In plain terms:

- **Self-host it for your own team, free, with no strings on internal use.**
  Use it, modify it, run it on your own servers.
- **The AGPL network clause applies only if you offer OpenGTM (or a modified
  version) as a service to other people over a network.** In that case you must
  make your modified source available to those users. Running it internally does
  not trigger that obligation.

This is not legal advice; read the full licence if you plan to offer OpenGTM as
a hosted service.

## Where it comes from

GTM OS is a fork of [OpenGTM](https://github.com/debpalash/OpenGTM) 4.2.0 by
Yupcha Softwares Private Limited and the OpenGTM contributors, also AGPLv3.
The repository's `NOTICE` keeps the original OpenGTM notice. Yupcha's
commercial licence and CLA cover OpenGTM itself, not GTM OS.

## Third-party components

- The optional [Reacher](https://github.com/reacherhq/check-if-email-exists)
  email-verification service is dual-licensed AGPL-3.0 / commercial. OpenGTM
  runs the AGPL build as a separate networked process; it is off unless
  `REACHER_ENABLED=1`.
- The n8n community node under `packages/n8n-nodes-yupcha` is MIT licensed so it
  can be published to the n8n registry.
- Python and JavaScript dependencies carry their own licences; see the Go
  module files (`go.sum`), `bun.lock` and the browser service's `uv.lock` for the exact versions shipped.
