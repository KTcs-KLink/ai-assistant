"""Exercise a loopback Worker using temporary synthetic demo accounts."""

import argparse
from hashlib import sha256
from http.client import HTTPConnection
import json
from pathlib import Path
from urllib.parse import urlencode

from prepare_local import APP, publisher_keys, read_json


HR = "/api/benefits/hr"
SESSION = "/api/benefits/session"


class Probe:
    def __init__(self, port):
        self.port = port
        self.cookie = ""

    def request(self, method, path, expected, data=None, origin=True):
        headers = {"Origin": f"http://127.0.0.1:{self.port}"} if origin else {}
        if self.cookie:
            headers["Cookie"] = self.cookie
        if data is not None:
            headers["Content-Type"] = "application/json"
        connection = HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            connection.request(method, path, json.dumps(data) if data is not None else None, headers)
            response = connection.getresponse()
            body = response.read()
            if response.status != expected:
                raise RuntimeError(f"{path}: expected {expected}, got {response.status}")
            if value := response.getheader("Set-Cookie"):
                assert "HttpOnly" in value and "Secure" in value and "SameSite=Strict" in value
                self.cookie = value.split(";", 1)[0]
            return body
        finally:
            connection.close()

    def get(self, path):
        return json.loads(self.request("GET", path, 200))


def run(snapshot, port):
    employee = Probe(port)
    staff = Probe(port)
    accounts = {row["username"]: row for row in read_json(snapshot / "local-accounts.json")}
    health = employee.get("/api/unified/health")
    assert health["runtime"] == "cloudflare-worker" and not health["full_parity_verified"]
    form_url = HR + "/work/public-forms/"
    employee.request("GET", form_url + "handover", 401)
    employee.request("GET", HR + "/evidence?" + urlencode({"q": "퇴직금"}), 401)
    employee.request("POST", SESSION + "/personal-login", 403, accounts["hr.b"], origin=False)

    for probe, username, role in ((employee, "hr.b", "employee"), (staff, "hr.a", "hr_staff")):
        reply = json.loads(probe.request("POST", SESSION + "/personal-login", 200, accounts[username]))
        assert reply["portal_role"] == role and reply["production_eligibility_verified"] is False
        assert probe.get(SESSION)["account_id"] == username
    employee.request("GET", "/api/control/admin/work-approvals", 403)
    staff.request("GET", "/api/control/admin/work-approvals", 501)

    forms = read_json(APP / "server/data/public_forms/catalog.json")["files"]
    assert health["form_count"] == len(forms) == 47
    for key, item in forms.items():
        blob = employee.request("GET", form_url + key, 200)
        assert sha256(blob).hexdigest() == item["sha256"], key
    handover = forms["handover"]
    private_path = "/__private/forms/" + handover["sha256"] + Path(handover["filename"]).suffix
    employee.request("GET", private_path, 404)
    assert health["source_count"] == 705
    tested_queries = []
    for query in ("퇴직금", "연차"):
        result = employee.get(HR + "/evidence?" + urlencode({"q": query}))
        source = next((row for row in result["sources"] if query in row["text"] or query in row["section"]), None)
        assert source and source["company"] == "KEPCO", query
        detail = employee.get(HR + "/sources/" + source["id"])
        assert detail["sha256"] == sha256(detail["text"].encode()).hexdigest() == source["sha256"]
        document = employee.request("GET", detail["original_url"], 200)
        assert detail["source_file_sha256"] == sha256(document).hexdigest(), query
        tested_queries.append({"query": query, "text_and_download_verified": True})

    employee.request("DELETE", SESSION, 204)
    staff.request("DELETE", SESSION, 204)
    employee.request("GET", form_url + "handover", 401)
    return {
        "runtime": health["runtime"],
        "local_only": True,
        "published": False,
        "full_parity_verified": False,
        "roles": ["employee", "hr_staff"],
        "unauthenticated_download_blocked": True,
        "raw_asset_path_blocked": True,
        "employee_staff_boundary_verified": True,
        "forms_exact_downloads": len(forms),
        "additional_forms_exact_downloads": len(set(forms) - publisher_keys()),
        "source_rows": health["source_count"],
        "lexical_source_queries": tested_queries,
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("snapshot", type=Path)
    cli.add_argument("--port", type=int, default=19017)
    args = cli.parse_args()
    result = json.dumps(run(args.snapshot, args.port), ensure_ascii=False, indent=2) + "\n"
    (args.snapshot / "verification.json").write_text(result, encoding="utf-8")
    print(result)
