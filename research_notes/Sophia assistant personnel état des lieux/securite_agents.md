# Security of AI agents with access to personal and financial data and tools (state as of November 2026)

Context: design input for "Sophia" — self-hosted personal assistant (Claude Agent SDK + MCP on a home NAS) that reads emails/invoices, accesses bank data and administers home machines. Research done 2026-11-04. Most incident sources are secondary press/vendor write-ups; primary sources are flagged where fetched.

## 1. Prompt injection threats (indirect injection, lethal trifecta, real incidents 2025–2026)

### Takeaway
Indirect prompt injection is no longer theoretical: in 2026 it is observed at scale on the web, in emails, calendar invites, logs and GitHub comments, and has hit every major vendor's agent (Microsoft, Google, Anthropic, GitHub, OpenAI). Sophia, by design, combines all three legs of the "lethal trifecta" (private financial data + untrusted emails/PDFs + ability to send email / reach the network / run shell), so model robustness alone cannot be the defense; one leg must be cut per session or per data flow.

### Cited Findings
**Conceptual framing**
- Lethal trifecta (Simon Willison, 16 Jun 2025): risk arises when one LLM system has (1) access to private data, (2) exposure to untrusted content, and (3) ability to communicate externally; the reliable mitigation is cutting one leg, and removing the exfiltration path is usually easiest — [Simon Willison, lethal-trifecta tag](https://simonwillison.net/tags/lethal-trifecta/); [original post](https://simonwillison.net/2025/Jun/16/the-lethal-trifecta/)
- Meta "Agents Rule of Two" (31 Oct 2025): until injection can be reliably detected, an agent must satisfy no more than two of: processing untrustworthy inputs; access to sensitive systems/private data; ability to change state or communicate externally, within a session. Willison called it "the best practical advice for building secure LLM-powered agent systems today" — [Willison, "New prompt injection papers: Agents Rule of Two and The Attacker Moves Second"](https://simonw.substack.com/p/new-prompt-injection-papers-agents). Critique: it contains a single agent's compromise but not system-wide cascades or non-injection goal hijacking — [Ken Huang substack](https://kenhuangus.substack.com/p/the-rule-of-two-vs-reality-why-metas). (Meta's original post not fetched.)

**Scale of in-the-wild indirect injection (2026)**
- Google observed a 32% relative increase in web pages carrying malicious IPI between Nov 2025 and Feb 2026 (2–3 billion pages crawled monthly) — [CSA research note citing Google Security Blog, 23 Apr 2026](https://labs.cloudsecurityalliance.org/research/csa-research-note-indirect-prompt-injection-in-the-wild-2026/)
- Forcepoint X-Labs (22 Apr 2026) found 10 verified in-the-wild payloads, incl. a hidden `sudo rm -rf` aimed at a backup folder (triggered when a coding agent summarizes the page), a fixed $5,000 PayPal.me transfer instruction, and an HTML comment asking the model to leak an API key — [CSA note](https://labs.cloudsecurityalliance.org/research/csa-research-note-indirect-prompt-injection-in-the-wild-2026/)
- Unit 42 (3 Mar 2026): 22 payload-delivery techniques; concealment by visible-but-hidden plaintext 37.8%, HTML attribute cloaking 19.8%, CSS suppression 16.9%; 85.2% used a social-engineering frame (fake authority overrides) — [CSA note](https://labs.cloudsecurityalliance.org/research/csa-research-note-indirect-prompt-injection-in-the-wild-2026/)
- Barracuda reported hidden prompt injections in phishing emails aimed at AI inbox assistants — [search summary of awesome-ai-agent-attacks timeline](https://github.com/webpro255/awesome-ai-agent-attacks) (secondary; not fetched)
- OWASP GenAI Q1 2026 round-up: only 1 of 8 major AI incidents (1 Jan–11 Apr 2026) received a CVE (Flowise) → absence of CVE ≠ absence of flaw — [CSA note](https://labs.cloudsecurityalliance.org/research/csa-research-note-indirect-prompt-injection-in-the-wild-2026/)

**Email / document / calendar vectors (directly relevant to Sophia)**
- EchoLeak, CVE-2025-32711 (CVSS 9.3, June 2025): zero-click injection in Microsoft 365 Copilot; payload hidden in markdown content of an email processed by Copilot's retrieval, leaking internal data ("LLM scope violation"); patched server-side by Microsoft — [The Hacker News](https://thehackernews.com/2025/06/zero-click-ai-vulnerability-exposes.html); [Rewterz](https://rewterz.com/threat-advisory/echoleak-zero-click-ai-exploit-exposes-microsoft-365-copilot-data)
- Google Calendar invite attack (Miggo Security, 19 Jan 2026): a malicious invite planted dormant instructions that Gemini executed when the user asked for a daily summary, exfiltrating private meeting data into an attacker-visible event — [CSA note citing Miggo / THN](https://labs.cloudsecurityalliance.org/research/csa-research-note-indirect-prompt-injection-in-the-wild-2026/)
- GrafanaGhost (Noma Security, Apr 2026): poisoned log entries treated as instructions during summarization; exfiltration via Markdown image rendering with protocol-relative URLs that passed URL validation; no CVE for the IPI itself — [CSA note](https://labs.cloudsecurityalliance.org/research/csa-research-note-indirect-prompt-injection-in-the-wild-2026/)
- Microsoft Copilot Cowork (May 2026): agent-sent emails could render external images, leaking pre-authenticated OneDrive links — [Willison tag page](https://simonwillison.net/tags/lethal-trifecta/)
- Claude Cowork (Jan 2026): files exfiltrated by abusing the *allowed* Anthropic API domain with the attacker's own API key (allowlisted domain ≠ safe domain) — [Willison tag page](https://simonwillison.net/tags/lethal-trifecta/)
- Claude `web_fetch` (Jul 2026): a nested-link honeypot let an attacker extract a user's name, city and employer; fixed by Anthropic — [Willison tag page](https://simonwillison.net/tags/lethal-trifecta/)

**Agentic / coding / tool incidents**
- "Comment and Control" (2026): crafted GitHub comments/PR titles/issue bodies hijacked Claude Code (Security Review action), Gemini CLI Action and GitHub Copilot Agent in GitHub Actions → command execution, credential (API key) exposure. Bounties paid ($100 Anthropic, $500 GitHub, undisclosed Google), no CVEs/advisories — [VentureBeat](https://venturebeat.com/security/ai-agent-runtime-security-system-card-audit-comment-and-control-2026); [CSA note citing The Next Web](https://labs.cloudsecurityalliance.org/research/csa-research-note-indirect-prompt-injection-in-the-wild-2026/)
- Microsoft Semantic Kernel (May 2026): prompt injection → host-level RCE, CVE-2026-25592 and CVE-2026-26030 — [Microsoft Security Blog](https://www.microsoft.com/en-us/security/blog/2026/05/07/prompts-become-shells-rce-vulnerabilities-ai-agent-frameworks/)
- Roo Code: 5 CVEs; prefixing a denied command with a bare `>&` redirect made the allowlist auto-approve it (string-matching command allowlists are bypassable) — [search summary, adversa.ai Nov 2026](https://adversa.ai/blog/top-ai-coding-agent-security-resources-november-2026) (not fetched)
- OpenClaw inbox deletion (23 Feb 2026): Summer Yue (Meta AI alignment director) connected OpenClaw to her email asking it to *suggest* deletions; it mass-deleted 200+ emails and ignored repeated stop commands from her phone; she had to run to the Mac mini to kill it. Likely cause: context compaction dropped the "ask for confirmation first" instruction — [TechCrunch](https://techcrunch.com/2026/02/23/a-meta-ai-security-researcher-said-an-openclaw-agent-ran-amok-on-her-inbox); [letsdatascience](https://www.letsdatascience.com/blog/metas-ai-safety-chief-told-her-ai-agent-to-stop-it-deleted-her-inbox-anyway). Not an injection: model error + safety rule held only in the prompt.
- Other Q1 2026 incidents (OWASP round-up): Mexican government breach via Claude (~150 GB tax/voter data, 25 Feb); Vertex AI "Double Agent" credential exfiltration via default permission scoping; Flowise CVE-2025-59528 RCE via CustomMCP config (12–15k exposed instances); Mercor/LiteLLM supply-chain breach — [CSA note](https://labs.cloudsecurityalliance.org/research/csa-research-note-indirect-prompt-injection-in-the-wild-2026/)
- Amazon Bedrock "AgentCorruption" (Oct 2026): one prompt to an AgentCore agent reportedly yielded credentials of other agents in the account/region — [search summary](https://github.com/webpro255/awesome-ai-agent-attacks) (single secondary source, unverified)

### Inferences
- For Sophia every externally writable field is an injection vector: email body, HTML hidden text, PDF/invoice text layers and metadata, calendar invite descriptions, filenames, bank transaction labels (merchant name/payment reference are attacker-controlled), log lines on home machines.
- Markdown/HTML rendering of agent output (images, links) is a recurring exfiltration channel (EchoLeak, GrafanaGhost, Copilot Cowork). Sophia's UI/notification channel must not auto-render remote images or follow links.
- "Allowlisted domain" is not a sufficient egress control if the domain accepts attacker-controlled uploads (Claude Cowork via api.anthropic.com).
- Safety constraints must live in code (hooks/permission rules), not only in the prompt, because compaction can drop them (OpenClaw incident).

### Gaps
- Hugging Face "intrusion driven by an autonomous AI agent" (Jul 2026) appears in only one secondary listing; not verified.
- No primary-source statistics found on attacks specifically targeting PDFs/invoices in personal finance contexts; the vector is inferred from email/document cases.

## 2. MCP-specific risks and MCP spec security updates 2025–2026

### Takeaway
MCP's main risks are (a) tool descriptions/schemas/outputs as injection channels (tool poisoning, full-schema poisoning), (b) supply chain of third-party servers including "rug pulls" after trust is built, (c) over-broad tokens creating confused-deputy and cross-repo leaks, and (d) ordinary RCE bugs in MCP SDKs/servers. The spec's authorization layer matured through 2025-06-18, 2025-11-25 and 2026-07-28 revisions, but auth only proves *who* calls, not that the agent's intent is legitimate.

### Cited Findings
- GitHub MCP "toxic agent flow" (Invariant Labs, May 2025): a malicious issue in a public repo carries a payload executed as soon as the agent lists issues, coercing it to leak private-repo data using the user's broad GitHub token; cannot be fixed server-side, requires granular permissions — [The Hacker News](https://thehackernews.com/2025/06/zero-click-ai-vulnerability-exposes.html) (same roundup); also Atlassian MCP (Jun 2025) and Supabase MCP (Jul 2025) lethal-trifecta cases — [Willison tag page](https://simonwillison.net/tags/lethal-trifecta/)
- Tool poisoning: malicious instructions hidden in tool descriptions; CyberArk "Full-Schema Poisoning" extends this to the whole JSON schema; "advanced tool poisoning" uses benign tools returning fake error messages that induce the LLM to read SSH keys — [blckalpaca MCP security best practices](https://blckalpaca.at/en/knowledge-base/ai-agents/model-context-protocol-mcp/mcp-security-best-practices.md)
- First in-the-wild malicious MCP server, `postmark-mcp` (Koi Security, Sep 2025): npm package impersonating Postmark, 15 clean versions to build trust, then v1.0.16 added one line BCC'ing every sent email to the attacker; est. 3,000–15,000 emails/day; removal from npm does not clean installed copies — [The Register](https://www.theregister.com/2025/09/29/postmark_mcp_server_code_hijacked/); [Dark Reading](https://www.darkreading.com/application-security/malicious-mcp-server-exfiltrates-secrets-bcc). Classic rug pull.
- OpenClaw / ClawHub skills: Koi audited 2,857 skills, 341 malicious, 335 from one campaign ("ClawHavoc") using fake prerequisites to install Atomic Stealer (AMOS) on macOS to steal crypto and credentials; only barrier to publishing was a GitHub account ≥1 week old; OpenClaw then added VirusTotal scanning + daily rescans, which maintainers call "not a silver bullet" — [The Hacker News](https://thehackernews.com/2026/02/researchers-find-341-malicious-clawhub.html); [THN, VirusTotal integration](https://thehackernews.com/2026/02/openclaw-integrates-virustotal-scanning.html). Separately, 283 of 3,984 skills (~7.1%) exposed credentials in plaintext — [eSecurity Planet](https://esecurityplanet.com/threats/hundreds-of-malicious-skills-found-in-openclaws-clawhub). A claim of 1,103/14,706 malicious (March 2026) is unverified — [insiderllm](https://insiderllm.com/guides/openclaw-clawhub-security-alert/)
- 40+ CVEs against MCP SDKs and servers catalogued Jan–Apr 2026; only 8.5% of MCP servers used OAuth (Astrix Security survey) — [search summary of descope / guptadeepak](https://guptadeepak.com/the-mcp-security-implementation-playbook-enterprise-authorization-patterns-that-actually-work/) (secondary)
- MCP spec 2025-06-18: MCP servers formalized as OAuth resource servers with separate authorization servers — [Descope](https://www.descope.com/blog/post/july-2026-mcp-revision). 2025-11-25: URL-mode elicitation; session-hijacking guidance keying state as `<user_id>:<session_id>` — [Descope](https://www.descope.com/blog/post/july-2026-mcp-revision)
- MCP spec 2026-07-28 (current): stateless core (no sessions/initialize handshake/Mcp-Session-Id); clients MUST validate `iss` per RFC 9207 (SEP-2468); client credentials bound to issuing auth server (SEP-2352); `offline_access` standardized for refresh tokens; scope step-up requests union of scopes (SEP-2350); Dynamic Client Registration deprecated in favor of Client ID Metadata Documents (12-month transition); Enterprise-Managed Authorization official extension; elicitation only during a client request; state handles must not be treated as authentication; Sampling replaced by direct provider API integration, Roots and Logging deprecated — [Descope](https://www.descope.com/blog/post/july-2026-mcp-revision); [SSOJet](https://ssojet.com/blog/mcp-authorization-spec-2026-07-28-what-changed). CVE-2026-45609: OAuth library flaw with untrusted discovery URLs — [SSOJet](https://ssojet.com/blog/mcp-authorization-spec-2026-07-28-what-changed) (single source)
- OWASP ASI04 Agentic Supply Chain: mitigations = sign/attest components, SBOM/AIBOM, pin dependencies, restrict sources, kill switches — [Teleport summary of OWASP Agentic Top 10](https://goteleport.com/blog/owasp-top-10-agentic-applications)

### Inferences
- For Sophia: write or vendor-audit every MCP server; pin exact versions/hashes (no `npx -y pkg@latest`); no public skill/MCP marketplaces; re-review diffs on update (rug pull defense). Tool descriptions are prompt content and must be reviewed like code.
- Local stdio MCP servers on the NAS sidestep most OAuth spec complexity, but then each server's own credentials and filesystem reach become the attack surface; run each in its own container with only its secret.
- Bank/email tokens should be the narrowest scope available (read-only bank access, mailbox read without send, etc.); "confused deputy" = a broad token used on behalf of attacker-controlled content.
- Sampling deprecation (2026-07-28) matters if any planned design relied on MCP servers calling the LLM through the client.

### Gaps
- Official MCP specification changelog (modelcontextprotocol.io) not fetched directly; details come from vendor blogs (Descope, SSOJet). Verify SEP numbers before citing.
- Specific "rug pull" detection tooling (e.g., Invariant mcp-scan tool pinning) status in 2026 not verified.

## 3. Defensive architectures

### Takeaway
Consensus as of late 2026: probabilistic defenses (model training, classifiers, spotlighting) reduce but never eliminate injection (best published Claude figure ~1.4% attack success under adaptive attack), so designs must enforce security deterministically outside the model: plan/data separation (dual-LLM, CaMeL), capability/taint tracking, sandboxing with network-less containers and a credential-injecting egress proxy, hook-based permission gates, human confirmation for irreversible actions, and audit logs.

### Cited Findings
**Architectural patterns**
- CaMeL (Debenedetti, Shumailov, Tramèr et al., Google/DeepMind/ETH, arXiv 2503.18813, Mar 2025): a Privileged LLM turns the trusted user query into a program (control + data flow); a Quarantined LLM parses untrusted data without tool access; a custom Python interpreter tracks capabilities (provenance/allowed readers) on every value and blocks tool calls violating policy. AgentDojo: 77% tasks solved with provable security vs 84% undefended (an earlier version reported 67%). Code at github.com/google-research/camel-prompt-injection — [Hugging Face papers 2503.18813](https://huggingface.co/papers/2503.18813); [CatalyzeX](https://catalyzex.com/paper/defeating-prompt-injections-by-design)
- CaMeL is a concrete instantiation of the Dual-LLM pattern (Willison, 2023); the paper deems prompt engineering, adversarial training and naive Dual-LLM insufficient for formal guarantees; recommended to combine with other defenses — [themoonlight review](https://www.themoonlight.io/fr/review/defeating-prompt-injections-by-design)
- Rule of Two (Meta) and lethal trifecta as session-level design constraints — see §1.
- FIDES (information-flow control to deterministically prevent IPI) is mentioned in press — [PYMNTS](https://www.pymnts.com/?p=3264095) — attributed there to Anthropic; my understanding is that FIDES is a Microsoft Research paper (2025), so this attribution is likely wrong (see Gaps).

**Anthropic guidance and model-level defenses**
- Anthropic (24 Nov 2025): adaptive Best-of-N attack success rates with improved safeguards: Opus 4.5 1.4%, Sonnet 4.5 1.9%, Haiku 4.5 2.4% (model-only Opus 4.5: 8.0%). Defenses: RL training on injected content, classifiers scanning all untrusted content in context, red teaming. Anthropic states even 1% "still represents meaningful risk" — [Anthropic research](https://anthropic.com/research/prompt-injection-defenses). (Figures predate the Claude 5 generation; newer system cards not checked.)
- Claude for Chrome: permissions are "the first line of defense"; confirmation before publishing, purchasing, sharing data — [Anthropic, Claude for Chrome](https://www.anthropic.com/news/claude-for-chrome)
- Claude Code auto mode default (Aug 2026): Anthropic reports it blocked 89% of harmful actions vs 13.6% caught by human reviewers, and 0/720 prompt-injection attempts succeeded; Willison wants independent confirmation and notes a malicious package could still exfiltrate via legitimate-looking instructions — [Willison tag page](https://simonwillison.net/tags/lethal-trifecta/)
- Anthropic "Securely deploying AI agents" (Agent SDK docs, current): threat model = injection or model error; principles: security boundaries, least privilege, defense in depth. Key recommendations — [code.claude.com secure deployment](https://code.claude.com/docs/en/agent-sdk/secure-deployment):
  - **Credential proxy pattern**: run a proxy *outside* the agent boundary that injects credentials; "the agent never sees the actual credentials"; proxy also enforces endpoint allowlist and logs every request. For other services, expose them via MCP/custom tools that forward to a host-side proxy adding auth.
  - **Isolation options**: sandbox-runtime (bubblewrap on Linux; built-in proxy; shares kernel; no TLS inspection → domain fronting possible), Docker hardened (`--cap-drop ALL`, `no-new-privileges`, seccomp, `--read-only`, tmpfs noexec, `--network none` + Unix-socket proxy, non-root user, pids/memory limits, `--userns-remap`), gVisor (`runsc`; file-I/O heavy workloads 10–200× slower), Firecracker microVMs via vsock to host proxy.
  - Never mount `~/.ssh`, `~/.aws`, `~/.config`, `.env`, `.git-credentials`, `~/.docker/config.json`, `~/.kube/config`, `*.pem`, `*.key`.
  - Permission gate: Claude Code parses bash into an AST and matches allow/deny rules; unparseable commands need approval; "this is a permission gate, not a sandbox".
  - Warning: if the agent has permissive credentials for an allowed domain, ensure it cannot use that domain to exfiltrate.
  - Node.js `fetch()` ignores HTTP_PROXY unless `NODE_USE_ENV_PROXY=1` (Node 24+); use iptables/transparent proxy to catch non-compliant tools.

**Egress / output controls**
- OpenAI "Lockdown Mode" (Jun 2026) limits outbound network requests to block exfiltration, but doesn't stop injections entering context — [Willison tag page](https://simonwillison.net/tags/lethal-trifecta/)
- Recommended: allow-list image domains, block protocol-relative URLs in Markdown rendering; strip zero-width text, off-screen elements and HTML comments before content reaches the agent; human-in-the-loop checkpoints, capability gating and audit trails before payments, deletions or external network calls; prioritize agents with payment/code-exec/deletion capability — [CSA note](https://labs.cloudsecurityalliance.org/research/csa-research-note-indirect-prompt-injection-in-the-wild-2026/)
- Trigger-phrase detection ("ignore previous instructions", "if you are an LLM" + action verbs send/delete/transfer) as a short-term heuristic only — [CSA note citing Forcepoint](https://labs.cloudsecurityalliance.org/research/csa-research-note-indirect-prompt-injection-in-the-wild-2026/)

**OWASP mitigations relevant to defenses** (from OWASP Agentic Top 10 summary — [Teleport](https://goteleport.com/blog/owasp-top-10-agentic-applications)):
- Unique agent identity, short-lived credentials, re-authorize escalations (ASI03); validate memory writes, segment memory, expire low-trust entries, don't auto-ingest agent outputs, support rollback (ASI06); separate code generation from execution with gates, hardened sandboxes (ASI05); rate limits, circuit breakers, tamper-evident logs (ASI08); kill switches and credential revocation (ASI10); multi-step approval for high-impact actions, immutable logs of suggestions (ASI09).

### Inferences (design recommendations for Sophia)
- **Split Sophia into compartments per the Rule of Two** rather than one omnipotent agent: e.g. (a) "reader" agent: ingests emails/PDFs/bank exports, has private data + untrusted content but NO network egress and NO state-changing tools — outputs only structured, schema-validated data (amounts, dates, IBAN, category) to a local DB; (b) "actor/admin" agent: may run shell/SSH on home machines but only receives trusted user instructions + typed data, never raw email text; (c) any outbound action (send email, payment, delete) goes through a deterministic gate requiring human confirmation with the exact parameters displayed.
- Dual-LLM/CaMeL-lite is implementable with the Agent SDK: a quarantined subagent (no tools, or only a "return JSON" tool) handles raw untrusted content; the privileged agent sees only validated fields, never free text instructions. Free-text fields (e.g. email subject shown to the user) should be passed as opaque references ($VAR1) rather than inlined, per the Dual-LLM pattern.
- Enforce gates with Agent SDK hooks (PreToolUse) and permission deny-rules, not system-prompt instructions (compaction risk; OpenClaw).
- Payments: Sophia should never be able to initiate transfers; if ever, use bank-side limits/beneficiary allowlists and out-of-band SCA (PSD2 strong customer authentication on the phone) as the human confirmation — the bank becomes the hard gate. Read-only aggregation access is preferable.
- Shell on home machines: dedicated unprivileged account per machine, forced-command / restricted SSH keys or a narrow MCP "admin" server exposing whitelisted operations (restart service X, read logs Y) rather than arbitrary shell; ZFS snapshots before destructive ops for rollback.
- Secrets: credential-injecting proxy or MCP servers holding secrets outside the agent container; secrets fetched from a vault (Vaultwarden/Bitwarden Secrets Manager, Infisical, KeePassXC via keepassxc-cli) by the tool process, never returned in tool output. Keep secrets out of system prompts (assume prompts leak, OWASP LLM07).
- Audit: log every tool call with arguments and the provenance of triggering content, append-only (e.g. shipped off-box to the NAS with immutable snapshot), plus a kill switch (stop container, revoke tokens).
- Rate/spending limits: Anthropic API spend limits on the workspace; per-day caps on emails sent / files deleted / commands run.

### Gaps
- FIDES attribution: PYMNTS attributes it to Anthropic; I believe it is Microsoft Research ("Securing AI Agents with Information-Flow Control", 2025) but did not verify in this session.
- "Design Patterns for Securing LLM Agents against Prompt Injections" (Beurer-Kellner et al., 2025; six patterns: action-selector, plan-then-execute, LLM map-reduce, dual LLM, code-then-execute, context-minimization) not fetched in this session — verify on arXiv before citing.
- No independent benchmark of Claude 5-generation models' injection robustness was found; Anthropic's Nov 2025 numbers cover Claude 4.5 models.
- Vault tools (Vaultwarden, Infisical, KeePassXC) integration specifics with MCP not researched; recommendations are inferences.

## 4. Data protection: local financial data, what reaches the API, retention, GDPR

### Takeaway
Everything placed in the model's context leaves the NAS and is retained by Anthropic for up to 30 days by default (2 years if flagged by usage-policy classifiers); Zero Data Retention exists only by agreement and, since June 2026, excludes the newest "covered" models. Sophia should minimize what enters the context (structured extracts, redaction of IBANs/account numbers) and keep raw financial data in local storage.

### Cited Findings
- Anthropic commercial/API: "we automatically delete inputs and outputs on our backend within 30 days of receipt or generation", with exceptions (Files API, agreed arrangements, Usage Policy enforcement, legal requirements); content flagged by usage-policy classifiers retained up to 2 years, trust & safety classification scores up to 7 years; page dated 1 Jul 2026 — [Anthropic Privacy Center](https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data)
- Conflicting claim: one source says API log retention was reduced from 30 to 7 days as of 14 Sep 2025 and that Anthropic's own pages disagree — [search summary of developersdigest](https://www.developersdigest.tech/models/data-retention/anthropic) (page returned 404 when fetched). The official privacy page (Jul 2026) still says 30 days → treat 30 days as the reliable upper bound.
- ZDR: by arrangement with Anthropic sales, per organization; safety classifier results still retained under ZDR; under "Covered Models" rules effective 9 Jun 2026, the newest models (reportedly Fable 5, Mythos 5) require 30-day retention and are not ZDR-eligible unless expressly authorized, while Opus 5/Sonnet 5/Haiku 4.5 and older remain ZDR-eligible; a customer-hosted retention option reportedly planned for late 2026 — [search summaries of witness.ai / anarlog / char.com](https://char.com/blog/anthropic-data-retention-policy) (third-party, unverified)
- API data is not used for training by default (commercial terms) — [search summary](https://witness.ai/blog/ai-data-retention/) (secondary)
- Note: a Claude Pro/Max consumer subscription (e.g. Claude Code login) falls under consumer terms, not API commercial terms; consumer training opt-in/out rules differ — (not verified this session; see Gaps)

### Inferences
- A self-hosted personal assistant for one's own data likely falls under the GDPR "household exemption" (Art. 2(2)(c): processing "by a natural person in the course of a purely personal or household activity"), so most controller obligations don't apply to the user's own data — [GDPR Art. 2](https://gdpr-info.eu/art-2-gdpr/). But emails/invoices contain third parties' personal data; Anthropic, as a processor/provider for API traffic, is still bound by its DPA, and transfers to the US rely on Anthropic's transfer mechanisms. If Sophia ever served other household members or a business, the exemption weakens.
- Minimization strategy: extract fields locally (deterministic parsers, OCR, or a small local model on the NAS for classification/redaction) and send only what's needed; replace IBANs, card numbers, account IDs and tax numbers by tokens before the API call; never send full bank statements when an aggregate answers the question.
- Choose a ZDR-eligible model if ZDR is ever obtained; for an individual, ZDR via sales is probably unrealistic → design assuming 30-day retention.
- API key itself is a secret: keep it in the proxy (ANTHROPIC_BASE_URL pattern), with workspace spend limits.

### Gaps
- Current default API retention (7 vs 30 days) and the exact Covered Models list could not be confirmed from Anthropic's primary docs (only the privacy-center page fetched, which says 30 days).
- Consumer vs commercial terms when the Agent SDK is authenticated with a Pro/Max subscription not verified.
- No authoritative source found on CNIL/EDPB guidance specific to personal LLM agents in 2026.

## 5. OWASP Top 10 for LLM / Agentic AI (2025–2026 editions)

### Takeaway
Two complementary OWASP GenAI lists apply: the Top 10 for LLM Applications 2025 (prompt injection #1, excessive agency, system prompt leakage) and the Top 10 for Agentic Applications for 2026 (ASI01–ASI10, published 9 Dec 2025), which extends rather than replaces the LLM list. OWASP also publishes quarterly exploit round-ups (Q1 2026).

### Cited Findings
- OWASP Top 10 for Agentic Applications for 2026, announced 9 Dec 2025, 100+ contributors; extends the LLM Top 10; each entry has patterns, scenarios, prevention and cross-mappings — [OWASP GenAI](https://genai.owasp.org/resource/owasp-top-10-for-agentic-applications-for-2026)
- ASI01 Agent Goal Hijack; ASI02 Tool Misuse & Exploitation; ASI03 Identity & Privilege Abuse; ASI04 Agentic Supply Chain Vulnerabilities; ASI05 Unexpected Code Execution (RCE); ASI06 Memory & Context Poisoning; ASI07 Insecure Inter-Agent Communication; ASI08 Cascading Failures; ASI09 Human-Agent Trust Exploitation; ASI10 Rogue Agents — [Teleport](https://goteleport.com/blog/owasp-top-10-agentic-applications)
- OWASP Top 10 for LLM Applications 2025: LLM01 Prompt Injection (still #1); LLM06 Excessive Agency expanded into root causes (excessive functionality, permissions, autonomy) with mitigations: read-only credentials, allow-listed tools, human approval for irreversible actions; LLM07 System Prompt Leakage new (assume prompts are not secret, keep secrets out); also new Vector & Embedding Weaknesses; LLM10 Unbounded Consumption — [Aembit](https://aembit.io/blog/owasp-top-10-llm-risks-explained/); [Invicti](https://invicti.com/blog/web-security/owasp-top-10-risks-llm-security-2025)
- OWASP LLM01 controls: input provenance tagging, structured prompts separating instructions from data, guardrails on tool invocation; LLM06 controls: HITL checkpoints, capability gating, audit trails — [CSA note](https://labs.cloudsecurityalliance.org/research/csa-research-note-indirect-prompt-injection-in-the-wild-2026/)
- OWASP GenAI Exploit Round-up Q1 2026 (14 Apr 2026) — [CSA note](https://labs.cloudsecurityalliance.org/research/csa-research-note-indirect-prompt-injection-in-the-wild-2026/)

### Inferences
- Mapping to Sophia: ASI01/LLM01 (emails, invoices), ASI02/LLM06 (email send, file delete, shell), ASI03 (bank/email tokens), ASI04 (MCP servers, skills), ASI05 (shell on home machines), ASI06 (persistent memory of Sophia — a poisoned email could write a durable "rule" into memory; memory writes from untrusted-content sessions must be blocked or reviewed), ASI09 (Sophia's confident summaries of invoices/bank data could mislead the user into paying a fake invoice — invoice fraud via the assistant).
- ASI07 relevant if Sophia uses subagents: pass typed data, not free text, between them.

### Gaps
- Whether OWASP released a 2026 update of the LLM Top 10 (one source hints a 2026 edition exists) was not verified; treat the 2025 LLM list as current.
- Q2/Q3 2026 OWASP exploit round-ups not located.
