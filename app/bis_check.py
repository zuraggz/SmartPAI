"""TBC BIS sandbox check: sends TBC's own documented test requests (CLAUDE.md Appendix B).

The sandbox is mocked and answers only the exact requests in TBC's docs
(https://developers.tbcbank.ge/docs/bis-test-scenarios-transfers.md); other requests may give
undefined results. So this check replays those documented requests to prove the credentials,
token flow and endpoints work. No real money moves: it always uses the test host.

Run:  python -m app.bis_check     (needs TBC_BIS_CLIENT_ID / TBC_BIS_CLIENT_SECRET in .env)
"""
import json
import sys

from . import config
from .tbc import BisClient, TbcError

# Documented sandbox scenarios (copied from TBC's test-scenario pages)
SCENARIO_TRANSFER_WITHIN_BANK = {
    "transferType": "TransferWithinBank", "transferExternalId": "12345", "documentNumber": 10001, "position": 1,
    "debitAccount": {"accountNumber": "GE29TB7777777777777777", "accountCurrencyCode": "GEL"},
    "creditAccount": {"accountNumber": "GE29TB9999999999999999", "accountCurrencyCode": "GEL"},
    "amount": {"amount": 3.45, "currency": "GEL"},
    "description": "Transfer Within Bank", "additionalDescription": "Test transfer",
}
SCENARIO_STATUS_ID = 19806
SCENARIO_EXTERNAL_ID = "12345"
SCENARIO_BALANCE_IBAN = "GE48TB7873440574631292"


def run_sandbox_check(client_id: str | None = None, client_secret: str | None = None, transport=None) -> dict:
    # None means "use .env"; an explicit empty string means "no keys" (used by tests).
    client_id = config.TBC_BIS_CLIENT_ID if client_id is None else client_id
    client_secret = config.TBC_BIS_CLIENT_SECRET if client_secret is None else client_secret
    if not (client_id and client_secret):
        return {"ok": False, "steps": [], "message": "Add TBC_BIS_CLIENT_ID and TBC_BIS_CLIENT_SECRET to .env "
                                                     "(the Key and Secret of a myapps.tbcbank.ge app with "
                                                     "'BIS - Transfers - Test' and 'BIS - Accounts - Test'), "
                                                     "then restart the server."}
    kwargs = {"transport": transport} if transport else {}
    bis = BisClient(client_id, client_secret, mode="sandbox", **kwargs)  # always the test host
    steps = []

    def step(name, fn):
        try:
            result = fn()
            steps.append({"step": name, "ok": True, "result": result})
            return result
        except TbcError as e:
            body = e.body if isinstance(e.body, dict) else {}
            steps.append({"step": name, "ok": False,
                          "result": {"http": e.status, "code": body.get("code"), "title": body.get("title"),
                                     "traceId": body.get("traceId")}})
        except Exception as e:  # network errors etc.
            steps.append({"step": name, "ok": False, "result": {"error": str(e)[:200]}})
        return None

    if step("Get access token (OAuth client credentials)", lambda: {"token": "received"} if bis._token_value() else None) is None:
        return {"ok": False, "steps": steps, "message": "Couldn't get a token. Check the Key/Secret and that the "
                                                        "app has the BIS Test products enabled."}
    created = step("Create transfer: documented TransferWithinBank scenario (3.45 GEL)",
                   lambda: bis.single_transfer(SCENARIO_TRANSFER_WITHIN_BANK))
    # The docs show id 19806, but the live sandbox hands out its own ids, so ask about
    # the id it just returned (falling back to the documented one).
    new_id = None
    if isinstance(created, dict):
        ok_list = created.get("succeeded") or []
        if ok_list:
            new_id = ok_list[0].get("transferId") or ok_list[0].get("id")
    status_id = new_id or SCENARIO_STATUS_ID
    step(f"Transfer status for id {status_id}" + ("" if new_id else " (documented)"),
         lambda: bis.transfer_status(status_id))
    step(f"Look up transfer by external id {SCENARIO_EXTERNAL_ID}",
         lambda: {"transferId": bis.transfer_id_by_external(SCENARIO_EXTERNAL_ID)})
    step(f"Account balance {SCENARIO_BALANCE_IBAN} GEL", lambda: bis.balance(SCENARIO_BALANCE_IBAN, "GEL"))
    ok = all(s["ok"] for s in steps)
    return {"ok": ok, "steps": steps,
            "message": "All BIS sandbox calls worked." if ok else "Some BIS sandbox calls failed; see the steps."}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    report = run_sandbox_check()
    print(json.dumps(report, indent=2, ensure_ascii=False))
    sys.exit(0 if report["ok"] else 1)
