import base64
import hashlib
import hmac
from datetime import UTC, datetime, timedelta

import pytest

from apps.integrations.domain.email import (
    ADDRESS_ALPHABET,
    ADDRESS_TOKEN_LENGTH,
    DEFAULT_EMAIL,
    EMAIL_DOMAIN,
    MAX_ALLOWED_SENDERS,
    MAX_LOGGED_SUBJECT,
    EmailEdit,
    EmailSettings,
    ReceivedEmail,
    ReplyMode,
    address_slug,
    address_token_of,
    allowing,
    apply_email_edit,
    email_address,
    email_json,
    email_key,
    is_address_token,
    logged_extract,
    masked_email_address,
    offers_allow_sender,
    parse_email,
    parse_email_edit,
    parse_received_email,
    sender_allowed,
    sender_to_allow,
    svix_signature_matches,
)
from apps.integrations.domain.exceptions import (
    InvalidEmailSettings,
    InvalidInboundEmail,
    NoSenderToAllow,
)

TOKEN = "k7m2q9xd4r"
SECRET_BYTES = b"resend-signing-key-0123456789abc"
SECRET = "whsec_" + base64.b64encode(SECRET_BYTES).decode()  # pragma: allowlist secret
NOW = datetime(2026, 11, 9, 12, 0, tzinfo=UTC)
BODY = b'{"type":"email.received","data":{}}'


def _svix(msg_id: str = "msg_1", at: datetime = NOW, body: bytes = BODY) -> tuple[str, str]:
    timestamp = str(int(at.timestamp()))
    signed = f"{msg_id}.{timestamp}.".encode() + body
    digest = hmac.new(SECRET_BYTES, signed, hashlib.sha256).digest()
    return timestamp, "v1," + base64.b64encode(digest).decode()


def _matches(
    *, secret: str = SECRET, msg_id: str = "msg_1", timestamp: str, signatures: str
) -> bool:
    return svix_signature_matches(
        secret, msg_id=msg_id, timestamp=timestamp, body=BODY, signatures=signatures, now=NOW
    )


@pytest.mark.unit
class TestSvixSignature:
    def test_accepts_the_v1_signature_of_id_timestamp_and_body(self) -> None:
        timestamp, signature = _svix()

        assert _matches(timestamp=timestamp, signatures=signature) is True

    def test_accepts_one_matching_signature_among_several(self) -> None:
        timestamp, signature = _svix()

        assert _matches(timestamp=timestamp, signatures=f"v1,bm9wZQ== {signature}") is True

    @pytest.mark.parametrize("skew", [timedelta(minutes=5), -timedelta(minutes=5)])
    def test_accepts_a_timestamp_at_the_tolerance(self, skew: timedelta) -> None:
        timestamp, signature = _svix(at=NOW + skew)

        assert _matches(timestamp=timestamp, signatures=signature) is True

    @pytest.mark.parametrize("skew", [timedelta(minutes=5, seconds=1), -timedelta(minutes=6)])
    def test_refuses_a_timestamp_past_the_tolerance(self, skew: timedelta) -> None:
        timestamp, signature = _svix(at=NOW + skew)

        assert _matches(timestamp=timestamp, signatures=signature) is False

    def test_refuses_a_signature_of_another_message_id(self) -> None:
        timestamp, signature = _svix(msg_id="msg_2")

        assert _matches(timestamp=timestamp, signatures=signature) is False

    def test_refuses_a_signature_of_another_body(self) -> None:
        timestamp, signature = _svix(body=b"{}")

        assert _matches(timestamp=timestamp, signatures=signature) is False

    def test_refuses_another_version(self) -> None:
        timestamp, signature = _svix()

        assert _matches(timestamp=timestamp, signatures=signature.replace("v1,", "v2,")) is False

    @pytest.mark.parametrize("signatures", ["", "v1,", "v1,é", "garbage"])
    def test_refuses_a_missing_or_malformed_signature(self, signatures: str) -> None:
        timestamp, _ = _svix()

        assert _matches(timestamp=timestamp, signatures=signatures) is False

    @pytest.mark.parametrize("timestamp", ["", "soon", "1e9", "1" * 400, "1" * 5000, "١٧٦٢"])
    def test_refuses_a_timestamp_that_is_not_seconds(self, timestamp: str) -> None:
        _, signature = _svix()

        assert _matches(timestamp=timestamp, signatures=signature) is False

    @pytest.mark.parametrize(
        "secret",
        [
            "",
            base64.b64encode(SECRET_BYTES).decode(),  # without whsec_
            "whsec_not base64!",
            "whsec_" + base64.b64encode(b"another key").decode(),
        ],
    )
    def test_refuses_with_a_wrong_or_malformed_secret(self, secret: str) -> None:
        timestamp, signature = _svix()

        assert _matches(secret=secret, timestamp=timestamp, signatures=signature) is False


def _payload(**data: object) -> dict[str, object]:
    base: dict[str, object] = {
        "email_id": "56761188-7520-42d8-8898-ff6fc54ce618",
        "from": "Ana <ana@example.com>",
        "to": [f"alerts-{TOKEN}@{EMAIL_DOMAIN}"],
        "message_id": "<111-222-333@email.example.com>",
        "subject": "Disk full",
    }
    return {"type": "email.received", "created_at": "2026-11-09T12:00:00Z", "data": base | data}


@pytest.mark.unit
class TestParseReceivedEmail:
    def test_reads_the_metadata_of_an_email_received_event(self) -> None:
        payload = _payload(cc=["bob@example.com"], received_for=["fw@example.com"])

        assert parse_received_email(payload) == ReceivedEmail(
            email_id="56761188-7520-42d8-8898-ff6fc54ce618",
            message_id="<111-222-333@email.example.com>",
            sender="Ana <ana@example.com>",
            recipients=(f"alerts-{TOKEN}@{EMAIL_DOMAIN}", "bob@example.com", "fw@example.com"),
            subject="Disk full",
        )

    def test_reads_bcc_recipients_too(self) -> None:
        received = parse_received_email(_payload(to=[], bcc=[f"x-{TOKEN}@{EMAIL_DOMAIN}"]))

        assert received is not None
        assert received.recipients == (f"x-{TOKEN}@{EMAIL_DOMAIN}",)

    def test_missing_optional_fields_are_empty(self) -> None:
        payload = _payload()
        data = payload["data"]
        assert isinstance(data, dict)
        del data["message_id"], data["subject"]

        received = parse_received_email(payload)

        assert received is not None
        assert (received.message_id, received.subject) == ("", "")

    def test_another_event_is_none(self) -> None:
        assert parse_received_email({"type": "email.sent", "data": {}}) is None

    @pytest.mark.parametrize(
        "payload",
        [
            [],
            {"data": {}},
            {"type": "email.received"},
            {"type": "email.received", "data": []},
            _payload(email_id=""),
            _payload(email_id=7),
            _payload(**{"from": None}),
            _payload(to="ana@example.com"),
            _payload(to=[1]),
            _payload(subject=["x"]),
            _payload(message_id=3),
        ],
    )
    def test_refuses_a_malformed_event(self, payload: object) -> None:
        with pytest.raises(InvalidInboundEmail):
            parse_received_email(payload)


@pytest.mark.unit
class TestAddress:
    def test_is_the_slug_of_the_name_and_the_token_on_the_inbound_domain(self) -> None:
        assert email_address("Grafana alerts!", TOKEN) == f"grafana-alerts-{TOKEN}@in.symban.app"

    @pytest.mark.parametrize(
        ("name", "slug"),
        [
            ("  Ops / Pager  ", "ops-pager"),
            ("Ação Rápida", "acao-rapida"),
            ("a" * 30, "a" * 20),
            ("abcdefghijklmnopqrs tuv", "abcdefghijklmnopqrs"),
            ("!!!", "inbox"),
            ("日本", "inbox"),
        ],
    )
    def test_the_slug_is_lowercase_ascii_letters_digits_and_hyphens(
        self, name: str, slug: str
    ) -> None:
        assert address_slug(name) == slug

    def test_the_masked_address_hides_the_token(self) -> None:
        assert masked_email_address("Grafana alerts") == "grafana-alerts-••••@in.symban.app"

    @pytest.mark.parametrize(
        "recipient",
        [
            f"grafana-alerts-{TOKEN}@in.symban.app",
            f"Alerts <ops-{TOKEN}@in.symban.app>",
            f"OTHER-NAME-{TOKEN.upper()}@IN.SYMBAN.APP",
            f"{TOKEN}@in.symban.app",
        ],
    )
    def test_the_token_is_what_follows_the_last_hyphen(self, recipient: str) -> None:
        assert address_token_of(recipient) == TOKEN

    @pytest.mark.parametrize(
        "recipient",
        [
            f"alerts-{TOKEN}@symban.app",
            f"alerts-{TOKEN}@in.symban.app.evil.com",
            "alerts-short@in.symban.app",
            "alerts-k7m2q9xd4r1@in.symban.app",
            "alerts-k7m2q9xd4l@in.symban.app",  # l is not in the alphabet
            "not an address",
            "",
        ],
    )
    def test_anything_else_has_no_token(self, recipient: str) -> None:
        assert address_token_of(recipient) is None

    def test_tokens_are_ten_characters_of_an_unambiguous_alphabet(self) -> None:
        assert ADDRESS_TOKEN_LENGTH == 10
        assert not set("01ilo") & set(ADDRESS_ALPHABET)
        assert is_address_token(TOKEN) is True
        assert is_address_token("k7m2q9xd4") is False


def _settings(*allowed: str, accept_any: bool = False) -> EmailSettings:
    return EmailSettings(allowed_senders=allowed, accept_any=accept_any)


@pytest.mark.unit
class TestSenderAllowed:
    def test_nobody_by_default(self) -> None:
        assert sender_allowed("ana@example.com", DEFAULT_EMAIL) is False

    def test_a_listed_address_ignoring_case_and_display_name(self) -> None:
        assert sender_allowed("Ana <ANA@Example.com>", _settings("ana@example.com")) is True

    def test_a_listed_domain(self) -> None:
        assert sender_allowed("bob@example.com", _settings("@example.com")) is True

    def test_not_a_subdomain_of_a_listed_domain(self) -> None:
        assert sender_allowed("bob@mail.example.com", _settings("@example.com")) is False

    def test_not_another_address(self) -> None:
        assert sender_allowed("bob@example.com", _settings("ana@example.com")) is False

    def test_anyone_when_accept_any(self) -> None:
        assert sender_allowed("whoever@else.org", _settings(accept_any=True)) is True

    def test_never_an_unreadable_sender(self) -> None:
        assert sender_allowed("nobody", _settings("@example.com")) is False


@pytest.mark.unit
class TestOffersAllowSender:
    def test_a_sender_turned_away_for_not_being_allowed(self) -> None:
        refused = "The sender is not allowed."

        assert offers_allow_sender(refused, "bob@acme.com", _settings("ana@acme.com")) is True

    def test_not_once_the_sender_is_allowed(self) -> None:
        refused = "The sender is not allowed."

        assert offers_allow_sender(refused, "bob@acme.com", _settings("@acme.com")) is False
        assert offers_allow_sender(refused, "bob@acme.com", _settings(accept_any=True)) is False

    def test_not_for_another_reason(self) -> None:
        unverified = "Failed DKIM and DMARC: the sender could not be verified."

        assert offers_allow_sender(unverified, "bob@acme.com", _settings()) is False

    def test_not_without_a_logged_sender(self) -> None:
        assert offers_allow_sender("The sender is not allowed.", "", _settings()) is False


@pytest.mark.unit
class TestSenderToAllow:
    def test_the_sender_of_an_email_turned_away_for_it(self) -> None:
        assert sender_to_allow("The sender is not allowed.", " Bob@Acme.com ") == "bob@acme.com"

    def test_nobody_for_another_reason(self) -> None:
        with pytest.raises(NoSenderToAllow):
            sender_to_allow("Failed DKIM and DMARC: the sender could not be verified.", "b@a.com")

    def test_nobody_without_a_logged_sender(self) -> None:
        with pytest.raises(NoSenderToAllow):
            sender_to_allow("The sender is not allowed.", "")


@pytest.mark.unit
class TestAllowing:
    def test_adds_the_sender_and_keeps_the_rest(self) -> None:
        edit = allowing("bob@acme.com", _settings("ana@example.com", accept_any=True))

        assert edit == EmailEdit(allowed_senders=("ana@example.com", "bob@acme.com"))

    def test_a_listed_sender_changes_nothing(self) -> None:
        edit = allowing("ana@example.com", _settings("ana@example.com"))

        assert edit.allowed_senders == ("ana@example.com",)

    def test_a_full_list_is_refused(self) -> None:
        full = _settings(*(f"s{n}@example.com" for n in range(50)))

        with pytest.raises(InvalidEmailSettings, match="At most 50"):
            allowing("bob@acme.com", full)


@pytest.mark.unit
class TestEmailSettings:
    def test_round_trip_through_json(self) -> None:
        settings = EmailSettings(("ana@example.com", "@corp.io"), True, ReplyMode.NEW, False)

        assert parse_email(email_json(settings)) == settings

    def test_default_json(self) -> None:
        assert email_json(DEFAULT_EMAIL) == {
            "allowed_senders": [],
            "accept_any": False,
            "replies": "comment",
            "keep_attachments": True,
        }

    def test_parses_an_edit_normalizing_senders(self) -> None:
        edit = parse_email_edit(
            {
                "allowed_senders": [" Ana@Example.com ", "@Corp.IO", "ana@example.com"],
                "accept_any": True,
                "replies": "new",
                "keep_attachments": False,
            }
        )

        assert edit == EmailEdit(("ana@example.com", "@corp.io"), True, ReplyMode.NEW, False)

    def test_an_edit_may_give_one_part(self) -> None:
        assert parse_email_edit({"replies": "new"}) == EmailEdit(replies=ReplyMode.NEW)

    def test_applies_an_edit_keeping_what_it_leaves_out(self) -> None:
        current = EmailSettings(("ana@example.com",), False, ReplyMode.COMMENT, True)

        after = apply_email_edit(EmailEdit(accept_any=True), current)

        assert after == EmailSettings(("ana@example.com",), True, ReplyMode.COMMENT, True)

    @pytest.mark.parametrize(
        "value",
        [
            [],
            {},
            {"unknown": 1},
            {"allowed_senders": "ana@example.com"},
            {"allowed_senders": [3]},
            {"allowed_senders": ["ana"]},
            {"allowed_senders": ["ana@"]},
            {"allowed_senders": ["@"]},
            {"allowed_senders": ["@localhost"]},
            {"allowed_senders": ["a b@example.com"]},
            {"allowed_senders": ["<ana@example.com>"]},
            {"allowed_senders": ["ana@@example.com"]},
            {"allowed_senders": ["ana@example..com"]},
            {"allowed_senders": ["x" * 250 + "@example.com"]},
            {"allowed_senders": [f"a{n}@example.com" for n in range(MAX_ALLOWED_SENDERS + 1)]},
            {"accept_any": "yes"},
            {"keep_attachments": 1},
            {"replies": "reopen"},
        ],
    )
    def test_refuses_a_malformed_edit(self, value: object) -> None:
        with pytest.raises(InvalidEmailSettings):
            parse_email_edit(value)

    def test_takes_up_to_the_sender_limit(self) -> None:
        senders = [f"a{n}@example.com" for n in range(MAX_ALLOWED_SENDERS)]

        edit = parse_email_edit({"allowed_senders": senders})

        assert edit.allowed_senders == tuple(senders)


@pytest.mark.unit
class TestKeys:
    def test_the_key_is_the_message_id_without_brackets_in_lowercase(self) -> None:
        assert email_key(" <ABC-1@Mail.Example.com> ", "email-1") == "abc-1@mail.example.com"

    def test_without_a_message_id_it_is_the_email_id(self) -> None:
        assert email_key("", "email-1") == "email-1"
        assert email_key("<>", "email-1") == "email-1"

    def test_a_message_id_too_long_to_store_is_hashed(self) -> None:
        long_id = "x" * 200 + "@example.com"

        key = email_key(f"<{long_id}>", "email-1")

        assert key == "sha256:" + hashlib.sha256(long_id.encode()).hexdigest()


@pytest.mark.unit
class TestLoggedExtract:
    def test_keeps_the_sender_address_the_subject_line_and_the_email_id(self) -> None:
        received = ReceivedEmail(
            email_id="email-1",
            message_id="<m@x>",
            sender="Ana <Ana@Example.com>",
            recipients=(),
            subject="  Disk\n full  " + "x" * 200,
        )

        extracted = logged_extract(received)

        assert extracted.sender == "ana@example.com"
        assert extracted.email_id == "email-1"
        assert extracted.title == ("Disk full " + "x" * 200)[:MAX_LOGGED_SUBJECT]
        assert (extracted.description, extracted.group) == ("", "")
