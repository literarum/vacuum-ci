"""ECOVACS sign-in fix for the built-in Home Assistant (Vacuum 0.34.2).

Run by Home Assistant's own Python (Docker container, WSL or the venv), never by Vacuum's:

    python ecovacs_login2_patch.py            # patch, prints one JSON line
    python ecovacs_login2_patch.py --check    # only report

Why: since about 26-28 November 2026 ECOVACS answers the old device verification of a new
sign-in (user/login -> 1013, then user/sendEmailVerifyCode with EMAIL_VERIFY_DEVICE) with
"0003 Parameter error" for every account (home-assistant/core#194725,
mrbungle64/ecovacs-deebot.js#610). Home Assistant 2026.12.0 with deebot-client 18.7/18.8 can
therefore not add an ECOVACS account at all. The ECOVACS app signs in differently, and that way
works (confirmed by several people on 2026.11.3 and 2026.12.0, upstream draft
DeebotUniverse/client.py#1920):

    v2 user/login2 {encryptAccount, encryptPwd}          RSA PKCS#1 v1.5, plain password
      -> loginResult SUCCESS (uid, accessToken)  or  HIGH_RISK + riskTicket (new device)
    v1 user/sendEmailVerifyCode {verifyType: EMAIL_LOGIN_RISK_CHECK}   -> verifyId, e-mail
    v2 user/loginByRiskVerify {riskTicket, encryptEmail, verifyId, verifyCode}
      -> uid, accessToken; the rest (getAuthCode, loginByItToken) is unchanged.

The patch adds exactly this to deebot_client/authentication.py and passes the plain password
from the ECOVACS integration (config_flow.py, controller.py) - Home Assistant keeps it in the
config entry anyway. China and self-hosted servers keep the old sign-in. Everything else of
Home Assistant stays as it is; once the integration is set up it renews with the stored account
credentials, without the password.

All-or-nothing: if any expected line is missing (another version, or already fixed upstream),
no file is changed and the JSON says why. Idempotent: a patched file carries MARK."""
import importlib.util, json, os, sys

MARK = "VACUUM-LOGIN2"

AUTH = [
    # 1. v2 endpoints share the signed private API, only the path version differs.
    ('''    async def __call_private_api(
        self, endpoint: str, params: dict[str, str | int]
    ) -> Any:
        """Call a signed private authentication API endpoint."""
        url = urljoin(
            self._config.login_url,
            _PRIVATE_API_PATH_FORMAT.format(endpoint=endpoint, **self._meta),
        )''',
     '''    async def __call_private_api(
        self, endpoint: str, params: dict[str, str | int], api_version: str = "v1"
    ) -> Any:
        """Call a signed private authentication API endpoint."""
        url = urljoin(
            self._config.login_url,
            _PRIVATE_API_PATH_FORMAT.format(endpoint=endpoint, **self._meta).replace(
                "/v1/", "/" + api_version + "/", 1
            ),  # VACUUM-LOGIN2
        )'''),
    # 2. The plain password and the state of a risk check.
    ('''        on_account_credentials: Callable[[AccountCredentials], None] | None = None,
    ) -> None:
        self._config = config
''',
     '''        on_account_credentials: Callable[[AccountCredentials], None] | None = None,
        password: str | None = None,
    ) -> None:
        self._config = config
        # VACUUM-LOGIN2: the app's sign-in (login2) needs the plain password.
        self._password = password
        self._risk_ticket: str | None = None
        self._verify_id: str | None = None
'''),
    # 3. login2 first; the old login stays for China, self-hosted servers and as a fallback.
    ('''        _LOGGER.debug("Start login to EcovacsAPI")
        login_password_resp = await self.__call_login_api(
            self._account_id, self._password_hash
        )''',
     '''        _LOGGER.debug("Start login to EcovacsAPI")
        if self.__use_login2():
            try:
                return await self.__login2()
            except (DeviceVerificationRequiredError, InvalidAuthenticationError):
                raise
            except AuthenticationError:
                _LOGGER.debug("login2 failed, trying the old login", exc_info=True)
        login_password_resp = await self.__call_login_api(
            self._account_id, self._password_hash
        )'''),
    ('''    async def request_device_verification_code(self) -> None:
        """Request a one-time email code to verify the configured device ID."""
        encrypted_email = await self.__encrypt_account(self._account_id)
        await self.__call_private_api(
            "user/sendEmailVerifyCode",
            {
                "encryptEmail": encrypted_email,
                "verifyType": "EMAIL_VERIFY_DEVICE",
                "supportChar": "N",
                "isForce": "N",
            },
        )''',
     '''    def __use_login2(self) -> bool:
        # VACUUM-LOGIN2: ECOVACS' own cloud outside China, with the password at hand.
        return bool(
            self._password
            and self._config.country != COUNTRY_CHINA
            and ".ecovacs." in self._config.login_url
        )

    async def __login2(self) -> Credentials:
        """Sign in the way the ECOVACS app does (v2 user/login2)."""
        self._risk_ticket = None
        self._verify_id = None
        response = await self.__call_private_api(
            "user/login2",
            {
                "encryptAccount": await self.__encrypt_account(self._account_id),
                "encryptPwd": await self.__encrypt_account(self._password or ""),
            },
            api_version="v2",
        )
        data = self.__expect_dict(response, "Invalid login2 response")
        result = str(data.get("loginResult") or "")
        if result == "HIGH_RISK" and data.get("riskTicket"):
            # A new device: ECOVACS e-mails a code (EMAIL_LOGIN_RISK_CHECK).
            self._risk_ticket = str(data["riskTicket"])
            raise DeviceVerificationRequiredError(
                str(data.get("loginRiskScene") or "NEW_DEVICE")
            )
        if result in ("", "SUCCESS") and "accessToken" in data and "uid" in data:
            return await self.__complete_login(data, "Invalid login2 response")
        if "PASSWORD" in result or "ACCOUNT" in result or "USER" in result:
            raise InvalidAuthenticationError(result)
        msg = f"login2 rejected ({result or 'no result'})"
        raise AuthenticationError(msg)

    async def request_device_verification_code(self) -> None:
        """Request a one-time email code to verify the configured device ID."""
        encrypted_email = await self.__encrypt_account(self._account_id)
        response = await self.__call_private_api(
            "user/sendEmailVerifyCode",
            {
                "encryptEmail": encrypted_email,
                "verifyType": "EMAIL_LOGIN_RISK_CHECK"
                if self._risk_ticket
                else "EMAIL_VERIFY_DEVICE",
                "supportChar": "N",
                "isForce": "N",
            },
        )
        if isinstance(response, dict) and response.get("verifyId"):
            self._verify_id = str(response["verifyId"])'''),
    ('''        """Verify the configured device ID using a one-time email code."""
        encrypted_account = await self.__encrypt_account(self._account_id)
        response = await self.__call_private_api(
            "user/verifyDevice",''',
     '''        """Verify the configured device ID using a one-time email code."""
        if self._risk_ticket:
            # VACUUM-LOGIN2: the code of a login2 risk check.
            response = await self.__call_private_api(
                "user/loginByRiskVerify",
                {
                    "riskTicket": self._risk_ticket,
                    "encryptEmail": await self.__encrypt_account(self._account_id),
                    "verifyId": self._verify_id or "",
                    "verifyCode": verification_code.strip(),
                },
                api_version="v2",
            )
            data = self.__expect_dict(response, "Invalid loginByRiskVerify response")
            if str(data.get("loginResult") or "SUCCESS") != "SUCCESS":
                raise InvalidVerificationCodeError(str(data.get("loginResult")))
            self._risk_ticket = None
            return await self.__complete_login(data, "Invalid loginByRiskVerify response")
        encrypted_account = await self.__encrypt_account(self._account_id)
        response = await self.__call_private_api(
            "user/verifyDevice",'''),
    # 4. The public Authenticator passes the password through.
    ('''        account_credentials: AccountCredentials | None = None,
    ) -> None:
        self._auth_client = _AuthClient(
            config,
            account_id,
            password_hash,
            on_account_credentials=self._set_account_credentials,
        )''',
     '''        account_credentials: AccountCredentials | None = None,
        password: str | None = None,  # VACUUM-LOGIN2
    ) -> None:
        self._auth_client = _AuthClient(
            config,
            account_id,
            password_hash,
            on_account_credentials=self._set_account_credentials,
            password=password,
        )'''),
]

FLOW = [('''            user_input[CONF_USERNAME],
            md5(user_input[CONF_PASSWORD]),
        )''',
         '''            user_input[CONF_USERNAME],
            md5(user_input[CONF_PASSWORD]),
            password=user_input[CONF_PASSWORD],  # VACUUM-LOGIN2
        )''')]

CONTROLLER = [('''            config[CONF_USERNAME],
            md5(config[CONF_PASSWORD]),
''',
               '''            config[CONF_USERNAME],
            md5(config[CONF_PASSWORD]),
            password=config[CONF_PASSWORD],  # VACUUM-LOGIN2
''')]


def locate():
    """Paths of the three files, without importing Home Assistant."""
    deebot = importlib.util.find_spec("deebot_client")
    ha = importlib.util.find_spec("homeassistant")
    if not deebot or not deebot.submodule_search_locations:
        raise LookupError("deebot_client is not installed")
    if not ha or not ha.submodule_search_locations:
        raise LookupError("homeassistant is not installed")
    d = list(deebot.submodule_search_locations)[0]
    h = os.path.join(list(ha.submodule_search_locations)[0], "components", "ecovacs")
    return {"auth": (os.path.join(d, "authentication.py"), AUTH),
            "config_flow": (os.path.join(h, "config_flow.py"), FLOW),
            "controller": (os.path.join(h, "controller.py"), CONTROLLER)}


def plan(files):
    """New contents per file, or the reason nothing can be done."""
    texts = {}
    for name, (path, _) in files.items():
        with open(path, encoding="utf-8") as f:
            texts[name] = f.read()
    marked = [n for n, t in texts.items() if MARK in t]
    if len(marked) == len(texts):
        return "patched", {}
    if marked:
        return "partial", {}       # never touch a half-patched install (a person's own changes?)
    if "user/login2" in texts["auth"]:
        return "upstream", {}      # deebot-client signs in with login2 itself: nothing to do
    out = {}
    for name, (path, edits) in files.items():
        text = texts[name]
        for old, new in edits:
            if text.count(old) != 1:
                return "unsupported:" + name, {}
            text = text.replace(old, new)
        out[path] = text
    return "ok", out


def main(argv):
    try:
        files = locate()
        status, changes = plan(files)
        versions = {}
        try:
            from importlib.metadata import version
            versions = {"deebot_client": version("deebot-client"), "homeassistant": version("homeassistant")}
        except Exception:
            pass
        if status == "ok" and "--check" not in argv:
            for path, text in changes.items():
                tmp = path + ".vacuum-tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write(text)
                os.replace(tmp, path)
            status = "applied"
        print(json.dumps({"status": status, **versions}))
        return 0
    except Exception as exc:   # report, never crash the caller's parsing
        print(json.dumps({"status": "error", "error": type(exc).__name__ + ": " + str(exc)[:300]}))
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
