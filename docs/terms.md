# What the providers' terms say

phasekit drives Claude Code (`claude -p`, `--resume`) and the Antigravity CLI (`agy`) without a
person at the keyboard. Four of its features touch on what the providers allow:

- **`phasekit account`**: picks a Claude Code configuration directory (`CLAUDE_CONFIG_DIR`, for
  example `~/.claude` or `~/.claude-b`), each with its own login.
- **`switchAccounts`**: when one Claude account's allowance runs out, phasekit carries the same
  conversation on under another account on the same machine that is not spent.
- **`limitFallback`**: when a target's model runs out of allowance, phasekit hands the task, in a
  fresh session, to the next model in a list (for example `agy:claude-opus-5-5-high`) instead of
  waiting for the reset.
- **`agyCredits`**: phasekit starts every agy session with `useG1Credits` off. `"agyCredits": true`
  turns it on, so a spent plan quota draws on purchased AI credits.

This page collects what the providers' own pages say about those features, quoted word for word.
It is not legal advice and draws no conclusion beyond the quotes. Where the quoted text does not
settle a question, the page says so. Whether a given use fits your provider's terms is yours to
check.

All pages were read on **2026-11-17**. Terms change. Before relying on a quote, read the page again
at its URL.

## Sources

| Provider | Page | URL | Date shown on the page |
| --- | --- | --- | --- |
| Anthropic | Consumer Terms of Service | https://www.anthropic.com/legal/consumer-terms | Effective Oct 8, 2025 (the version for consumers resident in the EEA or Switzerland; see [Unread pages](#unread-pages-and-limits)) |
| Anthropic | Usage Policy | https://www.anthropic.com/legal/aup | Effective Nov 12, 2026 |
| Anthropic | Commercial Terms of Service | https://www.anthropic.com/legal/commercial-terms | Effective Jun 17, 2025 |
| Anthropic | Claude Code: Legal and compliance | https://code.claude.com/docs/en/legal-and-compliance | none |
| Anthropic | Claude Code: Authentication | https://code.claude.com/docs/en/authentication | none |
| Anthropic | Claude Code: Error reference (usage limits) | https://code.claude.com/docs/en/errors | none |
| Anthropic | Claude Code: Manage costs effectively | https://code.claude.com/docs/en/costs | none |
| Anthropic | Claude Code: Run Claude Code programmatically | https://code.claude.com/docs/en/headless | none |
| Google | Google Antigravity Additional Terms of Service | https://antigravity.google/terms?hl=en | none |
| Google | Antigravity: Plans | https://antigravity.google/docs/plans/ | none |
| Google | Antigravity: Pricing | https://antigravity.google/pricing?hl=en | none |
| Google | Antigravity CLI: AI credits | https://antigravity.google/docs/cli/credits/ | none |
| Google | Antigravity CLI: Headless mode | https://antigravity.google/docs/cli/headless/ | none |
| Google | Google One Additional Terms of Service (the terms of the Google AI Pro plan) | https://one.google.com/terms-of-service?hl=en | Last Modified: October 1, 2026 |
| Google | Gemini subscriptions (Google AI Pro) | https://gemini.google/subscriptions/?hl=en | none |
| Google | Google Terms of Service | https://policies.google.com/terms?hl=en | Effective July 30, 2026 |
| Google | Generative AI Prohibited Use Policy | https://policies.google.com/terms/generative-ai/use-policy | Last Modified: December 17, 2024 |

## Which terms apply

**Anthropic.** The Claude Code legal page lists:

> Consumer Terms of Service - for Free, Pro, Max, and Ultra users

and says:

> Claude Code usage is subject to the Anthropic Usage Policy. Advertised usage limits for Pro, Max,
> and Ultra plans assume ordinary, individual usage of Claude Code and the Agent SDK.

**Google.** The Antigravity Additional Terms name three documents: "the Google Terms of Service (the
“Universal Terms”)", "these Google Antigravity Additional Terms of Service (the “Google Antigravity
Terms”)", and "the Google Privacy Policy (the “Privacy Policy”)". The plans page says:

> Google Antigravity is available to individual accounts under terms derived from Google’s Terms of
> Service, and to teams under Google Cloud terms in Gemini Enterprise.

> The plans on this page apply to personal Google Accounts.

The Gemini subscriptions page, where Google AI Pro is sold, says:

> By subscribing, you agree to terms for Google One, Google, and offers.

> You also need a personal Google Account that you manage on your own.

The Antigravity pricing page says:

> Google AI Pro and Ultra plans require a personal Google Account.

**Claude models on Antigravity.** The Antigravity Additional Terms say:

> If you select a third party or open source model as your main agent model, you will be subject to
> the terms of that model. For Anthropic specifically, you agree to be bound by its terms and
> conditions found at https://www.anthropic.com/legal/commercial-terms.

## The clauses, word for word

### More than one account

Anthropic, Claude Code: Authentication, section "Log in with multiple accounts":

> To stay signed in to multiple accounts at once, such as work and personal accounts, give each
> account its own configuration directory. When you start `claude`, set the `CLAUDE_CONFIG_DIR`
> environment variable to the directory for the account you want to use. Each directory has its own
> settings, session history, and claude.ai login or API key.

Anthropic, Usage Policy, under "Do Not Abuse Our Platform" ("This includes using our products or
services to:"):

> Coordinate malicious activity across multiple accounts, or create multiple accounts, to avoid
> detection, circumvent product guardrails, or generate identical or similar inputs that otherwise
> violate our Usage Policy

> Utilize automation in account creation or to engage in spammy behavior

> Circumvent a ban through the use of a different account, such as the creation of a new account,
> use of an existing account, or providing access to a person or entity that was previously banned

Google Terms of Service, in the list introduced by "You must not abuse, harm, interfere with, or
disrupt our services or systems — for example, by:":

> creating fake accounts or content, including fake reviews

> hiding or misrepresenting who you are in order to violate these terms

### Sharing an account

Anthropic, Consumer Terms, section 2:

> You may not share your Account login information, Anthropic API key, or Account credentials with
> anyone else or make your Account available to anyone else.

Anthropic, Consumer Terms, section 3:

> You are responsible for all activity under the account through which you access the Services.

Anthropic, Commercial Terms, D.5:

> Customer is responsible for all activity under its account.

Anthropic, Claude Code: Legal and compliance:

> Anthropic does not permit third-party developers to offer Claude.ai login into their own
> applications, or to route requests through Free, Pro, Max, or Ultra plan credentials on behalf of
> their users. Moreover, developers may not collect, store, or intermediate Claude.ai credentials or
> session tokens — sign-in to a Claude account must complete through Anthropic's own flow.

> Nor does it prevent an end user from signing in to the unmodified Claude Code binary with their
> own Claude subscription

Google Terms of Service:

> You’re responsible for what you do with your Google Account, including taking reasonable steps to
> keep your Google Account secure

Google One Additional Terms, section 6:

> Your Google One subscription may allow you to share certain benefits with your family group
> (“Family Sharing”).

### Usage limits and getting around them

Anthropic, Consumer Terms, section 4:

> Different types of Service (including paid-for Services under a Subscription) may have technical
> restrictions associated with them, for example, the number of Inputs you may submit to the Service
> or the number of Outputs you may receive within a certain period of time (“Technical
> Limitation”).

Anthropic, Consumer Terms, section 3:

> You also must not abuse, harm, interfere with, or disrupt our Services, including, for example,
> introducing viruses or malware, spamming or DDoSing Services, or bypassing any of our systems or
> protective measures.

Anthropic, Usage Policy, under "Do Not Abuse Our Platform":

> Intentionally bypass or interfere with capabilities, restrictions, or guardrails established
> within our products, including by circumvention of the account sign-up or log-in process or by
> instructing the model to produce harmful outputs (e.g., jailbreaking or prompt injection), without
> prior authorization from Anthropic

> Use stolen, fraudulent, or unauthorized payment methods, or otherwise evade payment for our
> services

> Engage in actions or behaviors that circumvent the guardrails or terms of other platforms or
> services

and, on enforcement:

> If we suspect that you may have violated our Usage Policy, we may warn you or throttle, limit,
> suspend, or terminate your access to our products and services.

Anthropic, Claude Code: Error reference, section on the session limit:

> Subscription plans include a rolling usage allowance.

> Claude Code blocks further requests until the reset time shown in the message. The session and
> weekly limits are shared across all models, so switching models doesn't restore access. The Opus
> and Sonnet limits each apply only to requests to that model family, so switching to a model
> outside the family with `/model` keeps you working.

Its "What to do" list offers: wait for the reset; the Desktop app's "Auto-continue when limits
reset"; `/model` to a model outside the family for an Opus or Sonnet limit; `/usage`;
`/usage-credits` "to buy additional usage on Pro, Max, and Ultra"; and upgrading the plan.
Switching to another account is not on the list. The "Manage costs effectively" page gives the same
choices.

Google Terms of Service, in the same list as above:

> spamming, hacking, or bypassing our systems or protective measures

and, on changes to the services:

> increasing or decreasing usage limits

Google, Generative AI Prohibited Use Policy:

> Abuse of, harm to, interference with, or disruption to Google’s or others’ infrastructure or
> services.

> Circumvention of abuse protections or safety filters

Antigravity: Plans:

> A high, generous quota, refreshed every five hours until the weekly limit is reached

> The baseline rate limits are primarily determined by available capacity and exist to prevent
> abuse.

> Usage limits for this service are subject to modification.

### Automated or unattended use

Anthropic, Consumer Terms, section 3, in the list introduced by "You may not access or use, or help
another person to access or use, our Services in the following ways:":

> Except when you are accessing our Services via an Anthropic API Key or where we otherwise
> explicitly permit it, to access the Services through automated or non-human means, whether
> through a bot, script, or otherwise.

Anthropic, Claude Code: Legal and compliance:

> OAuth authentication is intended exclusively for purchasers of Claude Free, Pro, Max, Ultra,
> Team, and Enterprise subscription plans and is designed to support ordinary use of Claude Code and
> other native Anthropic applications.

> Developers building products or services that interact with Claude's capabilities, including
> those using the Agent SDK, should use API key authentication through Claude Console or a supported
> cloud provider.

> Anthropic reserves the right to take measures to enforce these restrictions and may do so without
> prior notice.

Anthropic, Claude Code: Authentication:

> For CI pipelines, scripts, or other environments where interactive browser login isn't available,
> generate a one-year OAuth token with `claude setup-token`:

> This token authenticates with your Claude subscription and requires a Pro, Max, Ultra, Team, or
> Enterprise plan.

Anthropic, Claude Code: Run Claude Code programmatically:

> It's available as a CLI for scripts and CI/CD

> To run Claude Code in non-interactive mode, pass `-p` with your prompt

Anthropic, Claude Code: Manage costs effectively:

> Per-developer costs vary widely based on model selection, codebase size, and usage patterns such
> as running multiple instances or automation.

Google Antigravity Additional Terms:

> You must not abuse, harm, interfere with, or disrupt the Service. This includes, but is not
> limited to, using the Service in connection with products not provided by us. Using third party
> software, tools, or services to access the Service (e.g. using OpenClaw with Antigravity OAuth) is
> a breach of this Agreement. Such actions may be grounds for suspension or termination of your
> Antigravity and/or Gemini CLI accounts.

> You are solely responsible for: (a) the actions and tasks performed by an AI Agent; (b)
> determining whether the use an AI Agent is fit for its use case; (c) authorizing an AI Agent’s
> access and connection to data, applications, and systems; and (d) exercising judgment and
> supervision when and if an AI Agent is used in production environments to avoid any potential
> harm the AI Agent may cause.

Antigravity CLI: Headless mode:

> Run Antigravity CLI non-interactively to script agent tasks, integrate with CI pipelines, and
> capture machine-readable output.

> Note: Headless mode uses your cached credentials. Authenticate once with an interactive agy
> session first.

Google Terms of Service:

> using automated means to access content from any of our services in violation of the
> machine-readable instructions on our web pages (for example, robots.txt files that disallow
> crawling, training, or other activities)

### Paid AI credits

Antigravity: Plans:

> Users on Google AI Pro or Ultra plans can use purchased AI credits (or any one-time promotional
> credits) for additional overage usage above the baseline quota. AI credits are consumed at
> standard Gemini Enterprise consumption pricing.

> Once you exhaust the baseline quota for a particular model, credit usage is controlled by the AI
> Credit Overages user setting, which you can set to one of the following options:

> Never: Never use AI credits automatically; wait until the baseline quota refreshes before using
> this model further.

> Always: Always use AI credits when the baseline quota is exhausted (automatically switches back to
> using the baseline quota once it refreshes).

Antigravity CLI: AI credits (the page's settings example sets `"useG1Credits": true`):

> Set the Use AI Credits field to on to allow the CLI to use your personal credits when plan quotas
> are exhausted, or set it to off to restrict fallback billing.

Google One Additional Terms:

> You may not sell or transfer AI credits to another user or account, or attempt to sell or transfer
> AI credits.

## Each feature against the quoted text

"Not addressed" means none of the quoted pages speaks to the feature. "Ambiguous" means quoted
clauses bear on it but do not settle it. "Not applicable" means the feature does not use that
provider.

| phasekit feature | Anthropic | Google |
| --- | --- | --- |
| `phasekit account` (choose among `CLAUDE_CONFIG_DIR` logins) | **Ambiguous.** The Authentication page describes this mechanism for "multiple accounts at once, such as work and personal accounts", one `CLAUDE_CONFIG_DIR` each. The Consumer Terms forbid sharing login details or making an account "available to anyone else". The Usage Policy forbids creating multiple accounts to "circumvent product guardrails" and bypassing "restrictions". What the accounts are for decides which clause it meets, and the quotes do not say. | **Not applicable.** The command switches Claude accounts only. |
| `switchAccounts` (carry on under another Claude account when one runs out) | **Ambiguous.** No quoted text names switching accounts when a limit is reached. The clauses that bear on it: the Usage Policy's "Intentionally bypass or interfere with capabilities, restrictions, or guardrails established within our products" and "create multiple accounts, to ... circumvent product guardrails"; the Consumer Terms' "bypassing any of our systems or protective measures" and usage limits as a "Technical Limitation"; the legal page's "Advertised usage limits ... assume ordinary, individual usage". The error reference's "What to do" list (wait, auto-continue, `/model`, `/usage-credits`, upgrade) does not include switching accounts. The unattended run is itself covered by the row below. | **Not applicable.** It switches Claude accounts only. |
| `limitFallback` (hand the task to the next model when an allowance runs out) | **Ambiguous for a Claude model; not addressed for a move away from Anthropic.** The error reference says switching models "doesn't restore access" for the session and weekly limits, and that for the Opus or Sonnet limit "switching to a model outside the family with `/model` keeps you working". It says nothing about moving to another provider. Claude models on Antigravity fall under Anthropic's Commercial Terms, by the Antigravity terms. | **Ambiguous.** The Antigravity terms forbid "using the Service in connection with products not provided by us" and "Using third party software, tools, or services to access the Service". phasekit starts Google's own `agy` binary, which signs in through Google's own flow, and the headless page describes scripting agy. Whether a third-party orchestrator running that binary counts as "third party software ... to access the Service" is not settled by the text. Running out of quota with one provider and moving to another is not addressed. |
| `agyCredits` (let agy draw on purchased AI credits) | **Not applicable.** | **Addressed for the setting itself.** The plans page and the CLI credits page describe drawing on AI credits when the quota is spent as a user setting ("Never" or "Always"; "Use AI Credits" on or off). The Google One terms forbid transferring credits "to another user or account". The orchestrator question in the `limitFallback` row applies here too. |

Two more points apply to every unattended run, not only to these four features:

- **Anthropic.** The Consumer Terms forbid access "through automated or non-human means, whether
  through a bot, script, or otherwise", "Except when you are accessing our Services via an Anthropic
  API Key or where we otherwise explicitly permit it". The Claude Code docs describe `-p` for
  "scripts and CI/CD" and `claude setup-token` "For CI pipelines, scripts". The legal page says
  OAuth "is designed to support ordinary use of Claude Code" and that developers of products
  "should use API key authentication". Whether those docs count as the explicit permission, and
  whether a tool that drives the unmodified binary is such a product, is **ambiguous**.
- **Google.** The Antigravity terms' clause on "third party software, tools, or services" bears on
  phasekit driving agy at all, as in the `limitFallback` row: **ambiguous**.

## Unread pages and limits

- **Anthropic Consumer Terms outside the EEA and Switzerland.** anthropic.com served this machine
  only the version that says "These Terms apply to you if you are a consumer who is resident in the
  European Economic Area or Switzerland." The version for consumers resident elsewhere could not be
  fetched, and nothing here is quoted from it.
- **Google Terms of Service.** The version served was Google Ireland's. Versions for other
  countries were not read.
- **Google AI Pro plan terms.** No separate document for the plan was found. The subscription page
  points to "terms for Google One, Google, and offers". The Google One Additional Terms and the
  Google Terms of Service were read. The "offers" terms were not.
- **Dates.** The Antigravity terms, plans, pricing and CLI pages and the Claude Code docs show no
  effective date. Quotes from them stand as read on 2026-11-17.
- **Pages the quotes point to but that were not read**: the purchase pages for each Anthropic plan
  (the Consumer Terms send readers there for the "Technical Limitations"), Anthropic's Supplemental
  Credits Terms and Service Specific Terms, the Gemini CLI terms, Google Cloud and Gemini Enterprise
  terms, and the Google Privacy Policy.
