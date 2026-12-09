"""Print the GitHub issue a case starts from: the only input the agent gets."""
import json
import sys
import textwrap

case = {c["id"]: c for c in json.load(open("data/cases.json"))}[sys.argv[1]]
print(f"#{case['issue']}  {case['issue_title']}\n")
print(textwrap.shorten(case["issue_body"], 700, placeholder=" ..."))
