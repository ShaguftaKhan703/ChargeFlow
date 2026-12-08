"""Create explicit local demo accounts through the real signup API.

python scripts/create_demo_accounts.py --url http://127.0.0.1:18081
Existing accounts/passwords are never overwritten.
"""
import argparse
import json
import urllib.error
import urllib.parse
import urllib.request

PASSWORD = "ChargeFlowDemo!2026"
ACCOUNTS = (("Shagufta Demo", "shagufta.demo@example.com"),
            ("Demo Driver", "driver.demo@example.com"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:18081")
    args = parser.parse_args()
    parsed = urllib.parse.urlparse(args.url)
    if parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise SystemExit("Demo accounts are only created on a local ChargeFlow server")

    def post(action, body):
        request = urllib.request.Request(args.url.rstrip("/")+"/api/reservation/auth/"+action,
            data=json.dumps(body).encode(), headers={"Content-Type":"application/json","X-ChargeFlow-Request":"1"})
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return response.status
        except urllib.error.HTTPError as error:
            return error.code

    for name, email in ACCOUNTS:
        status = post("signup", {"name":name,"email":email,"password":PASSWORD})
        if status == 409:
            status = post("login", {"email":email,"password":PASSWORD})
        if status not in (200,201):
            raise SystemExit(f"Cannot prepare {email}: HTTP {status}. Existing passwords were preserved.")
        print(f"Local demo login: {email} | Password: {PASSWORD}")


if __name__ == "__main__":
    main()
