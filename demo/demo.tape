# Proofpatch demo. Records a real live run against a local SIE server.
# Render: vhs demo/demo.tape   (needs SIE on :8080 and the copilot CLI)
Output demo/raw/demo.mp4
Set Shell "bash"
Set FontSize 17
Set Width 1600
Set Height 900
Set Padding 24
Set Theme "Catppuccin Mocha"
Set TypingSpeed 25ms
Set WaitTimeout 15m

Hide
Type "cd ~/hackathons/infer-a-thon/app && source .venv/bin/activate && export PS1='$ ' && clear" Enter
Sleep 1s
Show

Type "# Proofpatch: a real GitHub bug report in, a fix proven by the project's own tests out." Enter
Type "# Superlinked SIE (self-hosted, Apple GPU) does triage, code search, rerank and the safety guard." Enter
Sleep 2s
Type "curl -s localhost:8080/v1/models | python -c 'import json,sys; print(*[m[\"name\"] for m in json.load(sys.stdin)[\"models\"] if m[\"loaded\"]], sep=chr(10))'  # SIE models loaded right now" Enter
Sleep 3s
Type "# Real issue: sqlglot #9490. The agent never sees upstream's fix or its tests." Enter
Type "python -c 'import json; c={x[\"id\"]:x for x in json.load(open(\"data/cases.json\"))}[\"sqlglot-9490\"]; print(c[\"issue_title\"]); print(c[\"issue_body\"][:600])'" Enter
Sleep 6s
Type "clear && python -m proofpatch run sqlglot-9490 --approve ask" Enter
Wait+Screen@15m /Commit this fix/
Sleep 4s
Type "y" Enter
Wait /\$ $/
Sleep 4s
Type "clear && git -C ../work/wt/sqlglot-9490-sie log --oneline -1" Enter
Sleep 3s
Type "# The guard: every tool call is checked by hard rules plus an SIE intent classifier." Enter
Type "python -m proofpatch guard" Enter
Wait /safe_wrongly_blocked/
Sleep 6s
Type "clear && cat results/SUMMARY.md" Enter
Sleep 12s
