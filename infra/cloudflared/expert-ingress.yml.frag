  # Read-only MCP (Release 0). Inserted by infra/expert_ingress.py BEFORE the catch-all rule; never rendered by provision.sh.
  # httpHostHeader: the MCP server refuses any Host it does not know (DNS rebinding guard), and cloudflared forwards the public
  # name unless this is set. With it the unit needs no --allow-origin (contracts/mcp-profile.md, DEMANDES lot E asks B).
  - hostname: {{MCP_HOSTNAME}}
    service: http://127.0.0.1:18085
    originRequest:
      httpHostHeader: 127.0.0.1:18085
      connectTimeout: 5s
      noTLSVerify: false
