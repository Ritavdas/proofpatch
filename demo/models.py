"""List the models the local SIE server has loaded right now."""
import httpx

for m in httpx.get("http://localhost:8080/v1/models").json()["models"]:
    if m["loaded"]:
        print("SIE loaded:", m["name"], "->", ", ".join(m["outputs"]))
