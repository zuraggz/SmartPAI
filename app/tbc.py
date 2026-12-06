"""TBC Bank API clients (CLAUDE.md Appendices A and B), plus in-memory mocks.

* TpayClient  - TBC E-Commerce (tpay). Production only: every call moves real money.
* BisClient   - Business Integration Services transfers. Sandbox or production.
* MockTpay / MockBis - same interface, no network. Used when TBC_MODE=mock (default).

Real clients use only the standard library (urllib). The HTTP layer is injectable so
tests can run them against recorded response shapes without touching the network.
"""
import base64
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from . import config
from .money import api_amount, to_minor


class TbcError(Exception):
    def __init__(self, message, status=None, body=None):
        super().__init__(message)
        self.status = status
        self.body = body


def urllib_transport(method: str, url: str, headers: dict, body: bytes | None, timeout: float = 30):
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _json(raw: bytes):
    try:
        return json.loads(raw.decode("utf-8")) if raw else {}
    except ValueError:
        return {"raw": raw[:500].decode("utf-8", "replace")}


# ---------------------------------------------------------------------------
# TBC E-Commerce (tpay) - Appendix A
# ---------------------------------------------------------------------------
class TpayClient:
    BASE = "https://api.tbcbank.ge"

    def __init__(self, api_key, client_id, client_secret, transport=urllib_transport, mode=None):
        if (mode or config.TBC_MODE) != "production":
            raise TbcError("TpayClient is production-only (tpay has no sandbox); set TBC_MODE=production")
        if not (api_key and client_id and client_secret):
            raise TbcError("TBC_API_KEY, TBC_ECOM_CLIENT_ID and TBC_ECOM_CLIENT_SECRET are required")
        self.api_key, self.client_id, self.client_secret = api_key, client_id, client_secret
        self.transport = transport
        self._token, self._token_exp = None, 0.0
        self._lock = threading.Lock()

    def _token_value(self, force=False) -> str:
        with self._lock:
            if force or not self._token or time.time() > self._token_exp - 3600:
                body = urllib.parse.urlencode({"client_id": self.client_id,
                                               "client_secret": self.client_secret}).encode()
                status, raw = self.transport("POST", f"{self.BASE}/v1/tpay/access-token",
                                             {"apikey": self.api_key,
                                              "Content-Type": "application/x-www-form-urlencoded"}, body)
                data = _json(raw)
                if status != 200:
                    raise TbcError(f"tpay token failed ({status}): {data.get('systemCode', '')}", status, data)
                self._token = data["access_token"]
                self._token_exp = time.time() + float(data.get("expires_in", 86400))
            return self._token

    def _call(self, method, path, payload=None, retry=True):
        headers = {"apikey": self.api_key, "Authorization": f"Bearer {self._token_value()}",
                   "Content-Type": "application/json"}
        body = json.dumps(payload).encode() if payload is not None else None
        status, raw = self.transport(method, f"{self.BASE}{path}", headers, body)
        if status == 401 and retry:
            self._token_value(force=True)
            return self._call(method, path, payload, retry=False)
        data = _json(raw)
        if status >= 400:
            raise TbcError(f"tpay {path} failed ({status}): {data.get('systemCode') or data.get('resultCode', '')}",
                           status, data)
        return data

    # A.5
    def create_payment(self, *, amount_minor, currency, returnurl, callback_url, merchant_payment_id,
                       description, save_card=False, methods=(5,), language="EN"):
        body = {"amount": {"currency": currency, "total": float(api_amount(amount_minor))},
                "returnurl": returnurl, "callbackUrl": callback_url,
                "merchantPaymentId": merchant_payment_id, "expirationMinutes": 12,
                "language": language, "description": description[:30], "methods": list(methods)}
        if save_card:
            body["saveCard"] = True
        data = self._call("POST", "/v1/tpay/payments", body)
        approval = next((l["uri"] for l in data.get("links", []) if l.get("rel") == "approval_url"), None)
        return {"pay_id": data["payId"], "status": data["status"], "approval_url": approval}

    # A.7
    def get_payment(self, pay_id):
        d = self._call("GET", f"/v1/tpay/payments/{urllib.parse.quote(pay_id)}")
        card = d.get("recurringCard") or {}
        return {"pay_id": d.get("payId", pay_id), "status": d.get("status"),
                "amount_minor": to_minor(d.get("amount", 0)), "currency": d.get("currency"),
                "result_code": d.get("resultCode"), "rec_id": card.get("recId"),
                "card_mask": card.get("cardMask"), "expiry": card.get("expiryDate")}

    # A.6 - customer-initiated (no `initiator`), held with preAuth
    def execute_saved_card(self, *, rec_id, amount_minor, currency, merchant_payment_id, pre_auth=True):
        d = self._call("POST", "/v1/tpay/payments/execution",
                       {"recId": rec_id, "money": {"amount": float(api_amount(amount_minor)), "currency": currency},
                        "preAuth": pre_auth, "merchantPaymentId": merchant_payment_id})
        return {"pay_id": d.get("payId"), "status": d.get("status")}

    def complete(self, pay_id, amount_minor):
        return self._call("POST", f"/v1/tpay/payments/{urllib.parse.quote(pay_id)}/completion",
                          {"amount": float(api_amount(amount_minor))})

    def cancel(self, pay_id, amount_minor):
        return self._call("POST", f"/v1/tpay/payments/{urllib.parse.quote(pay_id)}/cancel",
                          {"amount": float(api_amount(amount_minor))})


class MockTpay:
    """Simulates tpay: payment page, statuses, saved cards, pre-auth. No real money."""

    def __init__(self):
        self.payments: dict = {}
        self._lock = threading.Lock()

    def create_payment(self, *, amount_minor, currency, returnurl, callback_url, merchant_payment_id,
                       description, save_card=False, methods=(5,), language="EN"):
        pay_id = "mock-tpay-" + uuid.uuid4().hex[:10]
        with self._lock:
            self.payments[pay_id] = {"status": "Created", "amount_minor": amount_minor, "currency": currency,
                                     "returnurl": returnurl, "callback_url": callback_url,
                                     "merchant_payment_id": merchant_payment_id, "description": description,
                                     "save_card": save_card, "rec_id": None, "card_mask": None,
                                     "result_code": None}
        return {"pay_id": pay_id, "status": "Created",
                "approval_url": f"{config.PUBLIC_BASE_URL}/mock-bank/pay/{pay_id}"}

    def get_payment(self, pay_id):
        with self._lock:
            p = self.payments.get(pay_id)
            if not p:
                raise TbcError("payment not found", 400)
            return {"pay_id": pay_id, "status": p["status"], "amount_minor": p["amount_minor"],
                    "currency": p["currency"], "result_code": p["result_code"], "rec_id": p["rec_id"],
                    "card_mask": p["card_mask"], "expiry": "1229" if p["rec_id"] else None}

    def simulate_customer_pays(self, pay_id, succeed=True):
        """What happens on the (mock) bank payment page."""
        with self._lock:
            p = self.payments[pay_id]
            if p["status"] != "Created":
                return p
            if succeed:
                p["status"], p["result_code"] = "Succeeded", "approved"
                if p["save_card"]:
                    p["rec_id"] = "mock-rec-" + uuid.uuid4().hex[:12]
                    p["card_mask"] = "415479******" + str(1000 + len(self.payments))[-4:]
            else:
                p["status"], p["result_code"] = "Failed", "decline_general"
            return dict(p)

    def execute_saved_card(self, *, rec_id, amount_minor, currency, merchant_payment_id, pre_auth=True):
        pay_id = "mock-tpay-" + uuid.uuid4().hex[:10]
        declined = amount_minor > 100000  # mock card limit 1000 GEL -> shows a decline
        with self._lock:
            self.payments[pay_id] = {
                "status": "Failed" if declined else ("WaitingConfirm" if pre_auth else "Succeeded"),
                "amount_minor": amount_minor, "currency": currency, "rec_id": rec_id, "card_mask": None,
                "merchant_payment_id": merchant_payment_id, "save_card": False,
                "result_code": "decline_not_sufficient_funds" if declined else "approved"}
        return {"pay_id": pay_id, "status": self.payments[pay_id]["status"]}

    def complete(self, pay_id, amount_minor):
        with self._lock:
            self.payments[pay_id]["status"] = "Succeeded"
        return {"status": "Succeeded"}

    def cancel(self, pay_id, amount_minor):
        with self._lock:
            p = self.payments[pay_id]
            p["status"] = "Returned" if amount_minor >= p["amount_minor"] else "PartialReturned"
        return {}


# ---------------------------------------------------------------------------
# BIS transfers - Appendix B
# ---------------------------------------------------------------------------
BIS_STATUS = {  # TBC transfer status -> ours (Appendix B.5)
    "Initial state": "pending", "Draft": "pending", "Registered": "pending", "In progress": "pending",
    "Waiting for certification": "pending", "Finished": "succeeded", "Failed": "failed", "Error": "failed",
    "Cancelled": "cancelled", "Deleted": "cancelled",
}


def bis_status(status: str | None) -> str:
    return BIS_STATUS.get(status or "", "pending")


class BisClient:
    def __init__(self, client_id, client_secret, mode=None, transport=urllib_transport):
        mode = mode or config.TBC_MODE
        if mode not in ("sandbox", "production"):
            raise TbcError("BisClient needs TBC_MODE=sandbox or production")
        if not (client_id and client_secret):
            raise TbcError("TBC_BIS_CLIENT_ID and TBC_BIS_CLIENT_SECRET are required")
        self.base = "https://test-api.tbcbank.ge" if mode == "sandbox" else "https://api.tbcbank.ge"
        self.client_id, self.client_secret = client_id, client_secret
        self.transport = transport
        self._token, self._token_exp = None, 0.0
        self._lock = threading.Lock()

    def _token_value(self, force=False):
        with self._lock:
            if force or not self._token or time.time() > self._token_exp - 120:
                basic = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
                body = urllib.parse.urlencode({"grant_type": "client_credentials",
                                               "scope": "bab_transfers bab_accounts"}).encode()
                status, raw = self.transport("POST", f"{self.base}/oauth/token",
                                             {"Authorization": f"Basic {basic}",
                                              "Content-Type": "application/x-www-form-urlencoded"}, body)
                data = _json(raw)
                if status != 200:
                    raise TbcError(f"BIS token failed ({status}): {data.get('code', '')}", status, data)
                self._token = data["access_token"]
                self._token_exp = time.time() + float(data.get("expires_in", 3600))
            return self._token

    def _call(self, method, path, payload=None, retry=True):
        headers = {"Authorization": f"Bearer {self._token_value()}", "Content-Type": "application/json"}
        status, raw = self.transport(method, f"{self.base}{path}", headers,
                                     json.dumps(payload).encode() if payload is not None else None)
        if status == 401 and retry:
            self._token_value(force=True)
            return self._call(method, path, payload, retry=False)
        data = _json(raw)
        if status >= 400:
            raise TbcError(f"BIS {path} failed ({status}): {data.get('code', '')} {data.get('traceId', '')}",
                           status, data)
        return status, data

    def single_transfer(self, order: dict) -> dict:
        """POST /bab/v1/transfers/single with one order. Returns the raw 207 body."""
        _, data = self._call("POST", "/bab/v1/transfers/single", {"singleTransferOrders": [order]})
        return data

    def balance(self, iban: str, currency: str = "GEL") -> dict:
        _, d = self._call("GET", f"/bab/v1/accounts/{urllib.parse.quote(iban)}/balances/{currency}")
        return d

    def transfer_to_other_bank_gel(self, *, external_id, debit_iban, credit_iban, amount_minor,
                                   beneficiary_name, beneficiary_tax_code, description,
                                   additional_description=None):
        order = {"transferType": "TransferWithinBank" if credit_iban[4:6] == "TB"
                 else "TransferToOtherBankNationalCurrency",
                 "transferExternalId": external_id, "documentNumber": int(time.time()) % 2_000_000_000,
                 "position": 1,
                 "debitAccount": {"accountNumber": debit_iban, "accountCurrencyCode": "GEL"},
                 "creditAccount": {"accountNumber": credit_iban, "accountCurrencyCode": "GEL"},
                 "amount": {"amount": float(api_amount(amount_minor)), "currency": "GEL"},
                 "description": description[:140], "beneficiaryName": beneficiary_name}
        if beneficiary_tax_code:      # optional; TBC's documented within-bank example leaves it out
            order["beneficiaryTaxCode"] = beneficiary_tax_code
        if additional_description:
            order["additionalDescription"] = additional_description[:210]
        try:
            data = self.single_transfer(order)
        except TbcError as e:
            if (e.body or {}).get("code") == "DUPLICATED_SINGLE_TRANSFER_REQUEST":
                return {"transfer_id": self.transfer_id_by_external(external_id), "duplicate": True}
            raise
        if data.get("failed") or not data.get("succeeded"):
            errors = (data.get("failed") or [{}])[0].get("errors") or "no succeeded entry in the response"
            raise TbcError(f"BIS rejected the transfer: {errors}", 400, data)
        ok = data["succeeded"][0]
        return {"transfer_id": ok.get("transferId", ok.get("id")), "duplicate": False}

    def transfer_status(self, transfer_id):
        _, d = self._call("GET", f"/bab/v1/transfers/single/{transfer_id}/status")
        detail = d.get("singleTransferData") or d.get("transferData") or {}
        if isinstance(detail, list):
            detail = detail[0] if detail else {}
        status = d.get("status") or detail.get("transferStatus")
        return {"status": status, "ours": bis_status(status),
                "error": detail.get("errorDetailEN") or detail.get("failureReasonEn")}

    def transfer_id_by_external(self, external_id):
        _, d = self._call("GET", f"/bab/v1/transfers/single/{urllib.parse.quote(external_id)}")
        return d.get("transferId")


class MockBis:
    def __init__(self):
        self.transfers: dict = {}
        self.initial_status = "Finished"   # tests set "Waiting for certification" to mimic signing rules

    def transfer_to_other_bank_gel(self, *, external_id, debit_iban, credit_iban, amount_minor,
                                   beneficiary_name, beneficiary_tax_code, description,
                                   additional_description=None):
        for tid, t in self.transfers.items():
            if t["external_id"] == external_id:
                return {"transfer_id": tid, "duplicate": True}
        tid = 19000 + len(self.transfers) + 1
        self.transfers[tid] = {"external_id": external_id, "amount_minor": amount_minor,
                               "credit_iban": credit_iban, "status": self.initial_status}
        return {"transfer_id": tid, "duplicate": False}

    def transfer_status(self, transfer_id):
        st = self.transfers[transfer_id]["status"]
        return {"status": st, "ours": bis_status(st), "error": None}

    def balance(self, iban, currency="GEL"):
        return {"currentBalance": 50000, "availableBalance": 50000, "overdraftLimit": None, "currency": currency}

    def transfer_id_by_external(self, external_id):
        return next((tid for tid, t in self.transfers.items() if t["external_id"] == external_id), None)


# ---------------------------------------------------------------------------
_tpay = None
_bis = None


def tpay():
    global _tpay
    if _tpay is None:
        _tpay = MockTpay() if config.TBC_MODE != "production" else TpayClient(
            config.TBC_API_KEY, config.TBC_ECOM_CLIENT_ID, config.TBC_ECOM_CLIENT_SECRET)
    return _tpay


def bis():
    global _bis
    if _bis is None:
        _bis = MockBis() if config.TBC_MODE == "mock" else BisClient(
            config.TBC_BIS_CLIENT_ID, config.TBC_BIS_CLIENT_SECRET)
    return _bis


def reset_mocks():
    global _tpay, _bis
    _tpay = None
    _bis = None
