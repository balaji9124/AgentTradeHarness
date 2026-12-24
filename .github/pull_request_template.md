## Summary
<!-- Briefly describe what this PR changes and why. -->

## Area
- [ ] AI Agent Harness (MCP / OpenAPI 3.1 / `SKILL.md`)
- [ ] 9-Role Institutional Desk / SSRN Quant Engine
- [ ] Dashboard UI / Charts / Order Blocks
- [ ] Risk / Paper Broker / Security / SEBI Compliance
- [ ] Docs / CI / Tooling

## Safety & Verification Checklist
- [ ] `python3 -m unittest discover -s tests -q` passes locally
- [ ] `PAPER_ONLY` default, `allow_market_orders: false`, `<= 9 OPS`, and 2-step `preview -> confirm` safety locks remain intact
- [ ] No API keys, tokens, personal paths, logs, or local portfolio state files included
- [ ] Relevant docs (`README.md`, `skills/agent-trade-harness/SKILL.md`, `mcp_config.example.json`) updated if tools or behavior changed
