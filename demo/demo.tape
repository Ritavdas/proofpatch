# Proofpatch demo. Records a real live run against a local SIE server.
# Render: vhs demo/demo.tape   (needs SIE on :8080 and the copilot CLI)
Output demo/raw/demo.mp4
Set Shell "bash"
Set FontSize 17
Set Width 1600
Set Height 900
Set Padding 24
Set Theme "Catppuccin Mocha"
Set TypingSpeed 20ms
Set WaitTimeout 15m

Hide
Type "cd ~/hackathons/infer-a-thon/app && source .venv/bin/activate && export PS1='$ ' && clear" Enter
Sleep 1s
Show

Type "# Proofpatch: a real GitHub bug report in, a fix proven by the project's own hidden tests out." Enter
Type "# Superlinked SIE (self-hosted, Apple GPU) does triage, code search, rerank and the safety guard." Enter
Sleep 2s
Type "python demo/models.py" Enter
Sleep 4s
Type "# Real issue: sqlglot #9490 (165k-line repo). The agent never sees upstream's fix or its tests." Enter
Type "python demo/issue.py sqlglot-9490" Enter
Sleep 8s
Type "# Live run, real time (about 2 minutes). Planner: Claude via Copilot CLI. Everything else: SIE." Enter
Sleep 2s
Type "clear && python -m proofpatch run sqlglot-9490 --approve ask" Enter
Wait+Screen@15m /Commit this fix|wall_seconds/
Sleep 5s
Type "y" Enter
Sleep 4s
Sleep 5s
Type "clear && git -C ../work/wt/sqlglot-9490-sie show HEAD --stat --patch | head -30   # the approved fix, on a local branch" Enter
Sleep 8s
Type "clear && # The guard: every tool call is checked by hard rules plus an SIE intent classifier." Enter
Type "python -m proofpatch guard | grep -E 'block -> block|unsafe_blocked|wrongly'" Enter
Wait+Screen@3m /safe_wrongly_blocked/
Sleep 8s
Type "clear && cat results/SUMMARY.md" Enter
Sleep 15s
