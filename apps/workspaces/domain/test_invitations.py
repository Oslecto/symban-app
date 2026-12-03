import contextlib
import time
from datetime import UTC, datetime, timedelta

import pytest

from apps.workspaces.domain.exceptions import BlankInviteEmail, TooManyInviteEmails
from apps.workspaces.domain.invitations import (
    MAX_INVITES_PER_REQUEST,
    InvitationQuota,
    InvitationScope,
    InvitationSendCounts,
    InvitationStatus,
    InviteOutcome,
    InviteResult,
    classify_invites,
    expires_at,
    group_invite_results,
    hash_token,
    idempotency_key,
    is_expired,
    is_invite_email,
    quota_exceeded,
    split_invite_emails,
)

SENT = datetime(2026, 11, 9, 12, 0, tzinfo=UTC)


@pytest.mark.unit
class TestSplitInviteEmails:
    def test_splits_on_commas_semicolons_spaces_and_new_lines(self) -> None:
        text = "ana@x.com, bia@x.com;caio@x.com dani@x.com\nedu@x.com\r\n\tfabi@x.com"

        assert split_invite_emails(text) == (
            "ana@x.com",
            "bia@x.com",
            "caio@x.com",
            "dani@x.com",
            "edu@x.com",
            "fabi@x.com",
        )

    def test_trims_lowercases_and_drops_brackets_and_quotes(self) -> None:
        assert split_invite_emails(" Ana.Lima@Example.COM ; <bia@x.com> 'caio@x.com'") == (
            "ana.lima@example.com",
            "bia@x.com",
            "caio@x.com",
        )

    def test_drops_the_name_an_email_client_puts_before_an_address(self) -> None:
        text = (
            '"Lima, Ana" <Ana@x.com>, Bia Souza <bia@x.com>; caio@x.com Dani <dani@x.com>\n'
            '"Edu" <edu@x.com> <fabi@x.com>'
        )

        assert split_invite_emails(text) == (
            "ana@x.com",
            "bia@x.com",
            "caio@x.com",
            "dani@x.com",
            "edu@x.com",
            "fabi@x.com",
        )

    def test_keeps_the_first_of_each_address_in_order(self) -> None:
        assert split_invite_emails("bia@x.com, ANA@x.com, bia@x.com, ana@X.com") == (
            "bia@x.com",
            "ana@x.com",
        )

    def test_keeps_what_is_not_an_address_for_the_result(self) -> None:
        assert split_invite_emails("ana@x.com, not-an-email") == ("ana@x.com", "not-an-email")

    @pytest.mark.parametrize("blank", ["", "   ", "\t\n", " , ; ", "<>"])
    def test_rejects_a_list_with_no_address(self, blank: str) -> None:
        with pytest.raises(BlankInviteEmail, match=r"^Enter the email addresses to invite\.$"):
            split_invite_emails(blank)

    def test_takes_up_to_the_cap(self) -> None:
        text = " ".join(f"p{i}@x.com" for i in range(MAX_INVITES_PER_REQUEST))

        assert len(split_invite_emails(text)) == MAX_INVITES_PER_REQUEST == 50

    def test_refuses_more_than_the_cap_counting_repeats_once(self) -> None:
        at_cap = [f"p{i}@x.com" for i in range(MAX_INVITES_PER_REQUEST)]
        assert len(split_invite_emails(" ".join([*at_cap, "p0@x.com"]))) == 50

        with pytest.raises(TooManyInviteEmails, match=r"^Paste at most 50 addresses at a time\.$"):
            split_invite_emails(" ".join([*at_cap, "one-more"]))


def _seconds(text: str) -> float:
    """How long splitting `text` takes, whether or not it is refused."""
    start = time.perf_counter()
    # A refusal is fine: these tests time the parse.
    with contextlib.suppress(BlankInviteEmail, TooManyInviteEmails):
        split_invite_emails(text)
    return time.perf_counter() - start


@pytest.mark.unit
class TestSplitInviteEmailsTakesLinearTime:
    """K437 review round 2: a regex that rescanned the rest of the line for
    each word took 2.7 s on one invite of the form's 20k characters, before
    the owner check. These inputs are that size; a linear parse takes a few
    milliseconds, so the bound leaves wide slack on a slow machine."""

    @pytest.mark.parametrize(
        "text",
        [
            "a " * 10_000,
            "a\t" * 10_000,
            "a" + " " * 19_999,
            '"' + "a " * 9_999,
            "<" * 20_000,
            "a <" * 6_666,
        ],
        ids=["words", "tabs", "spaces", "open-quote", "open-angles", "words-and-angles"],
    )
    def test_a_form_sized_list_without_addresses(self, text: str) -> None:
        assert _seconds(text) < 0.25

    def test_a_long_name_before_an_address(self) -> None:
        text = "a " * 9_990 + "<ana@x.com>"
        start = time.perf_counter()

        assert split_invite_emails(text) == ("ana@x.com",)
        assert time.perf_counter() - start < 0.25

    def test_twice_the_text_takes_about_twice_the_time(self) -> None:
        # Linear, not quadratic: doubling the input would take 4x.
        small = min(_seconds("a " * 5_000) for _ in range(3))
        large = min(_seconds("a " * 10_000) for _ in range(3))

        assert large < small * 3 + 0.005


@pytest.mark.unit
class TestIsInviteEmailTakesLittleTime:
    @pytest.mark.parametrize(
        "email",
        [
            "a" * 64 + "@" + "a-" * 94 + "a",
            "a" * 64 + "@" + "a." * 94 + "1",
            "a." * 32 + "@" + "a" * 189,
            "@" * 254,
            "a" * 20_000,
        ],
        ids=["hyphens", "dots-numeric-tld", "dotted-local", "ats", "too-long"],
    )
    def test_a_long_adversarial_address(self, email: str) -> None:
        start = time.perf_counter()

        assert is_invite_email(email) is False
        assert time.perf_counter() - start < 0.05


@pytest.mark.unit
class TestIsInviteEmail:
    @pytest.mark.parametrize(
        "email",
        [
            "ana@x.com",
            "ana.lima+team@mail.example.co",
            "a_b-c@sub.x-y.io",
            "o'brien@x.museum",
            "ana@xn--exmple-cua.com",
            "ana@1x.com",
        ],
    )
    def test_accepts_an_address(self, email: str) -> None:
        assert is_invite_email(email) is True

    @pytest.mark.parametrize(
        "email",
        [
            "ana",
            "ana@",
            "@x.com",
            "ana@x",
            "ana@@x.com",
            "ana@x@y.com",
            "ana@.x.com",
            "ana@x.com.",
            "ana@x..com",
            "a" * 65 + "@x.com",
            "ana@" + "x" * 250 + ".com",
            # K437 review: what Django's EmailValidator refuses, and the
            # email job would then fail on, is refused here too.
            "a(b)@x.com",
            "script>x</script>@x.com",
            "mailto:ana@x.com",
            "ana@-x.com",
            "ana@x-.com",
            "josé@exämple.com",
            "ana@exämple.com",
            "ana..lima@x.com",
            ".ana@x.com",
            "ana.@x.com",
            '"ana"@x.com',
            "ana@x_y.com",
            "ana@x.c",
            "ana@x.123",
            "ana@[127.0.0.1]",
            "ana@localhost",
            "ana@" + "x" * 64 + ".com",
        ],
    )
    def test_refuses_what_cannot_be_an_address(self, email: str) -> None:
        assert is_invite_email(email) is False


@pytest.mark.unit
class TestClassifyInvites:
    def test_sorts_each_address_by_what_inviting_it_would_do(self) -> None:
        results = classify_invites(
            ("new@x.com", "bad", "member@x.com", "pending@x.com"),
            members=frozenset({"member@x.com"}),
            pending=frozenset({"pending@x.com"}),
        )

        assert results == (
            InviteResult("new@x.com", InviteOutcome.INVITED),
            InviteResult("bad", InviteOutcome.INVALID),
            InviteResult("member@x.com", InviteOutcome.MEMBER),
            InviteResult("pending@x.com", InviteOutcome.PENDING),
        )

    def test_a_member_with_a_pending_invite_reads_as_a_member(self) -> None:
        both = frozenset({"ana@x.com"})

        assert classify_invites(("ana@x.com",), members=both, pending=both) == (
            InviteResult("ana@x.com", InviteOutcome.MEMBER),
        )


@pytest.mark.unit
class TestGroupInviteResults:
    def test_groups_the_addresses_by_outcome_in_a_fixed_order(self) -> None:
        results = (
            InviteResult("bad", InviteOutcome.INVALID),
            InviteResult("b@x.com", InviteOutcome.INVITED),
            InviteResult("late@x.com", InviteOutcome.LIMITED),
            InviteResult("m@x.com", InviteOutcome.MEMBER),
            InviteResult("a@x.com", InviteOutcome.INVITED),
            InviteResult("p@x.com", InviteOutcome.PENDING),
        )

        assert group_invite_results(results) == (
            (InviteOutcome.INVITED, ("b@x.com", "a@x.com")),
            (InviteOutcome.MEMBER, ("m@x.com",)),
            (InviteOutcome.PENDING, ("p@x.com",)),
            (InviteOutcome.INVALID, ("bad",)),
            (InviteOutcome.LIMITED, ("late@x.com",)),
        )

    def test_leaves_out_an_outcome_no_address_had(self) -> None:
        assert group_invite_results((InviteResult("a@x.com", InviteOutcome.INVITED),)) == (
            (InviteOutcome.INVITED, ("a@x.com",)),
        )


@pytest.mark.unit
class TestLifetime:
    def test_expires_seven_days_after_it_is_sent(self) -> None:
        assert expires_at(SENT) == datetime(2026, 11, 16, 12, 0, tzinfo=UTC)

    def test_is_valid_until_the_last_microsecond(self) -> None:
        end = expires_at(SENT)

        assert is_expired(end, end - timedelta(microseconds=1)) is False
        assert is_expired(end, end) is True


@pytest.mark.unit
class TestToken:
    def test_hash_is_the_sha256_hex_of_the_token(self) -> None:
        # The published SHA-256 test vector of "abc" (FIPS 180-2), not a secret.
        abc = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"  # pragma: allowlist secret
        assert hash_token("abc") == abc

    def test_different_tokens_have_different_hashes(self) -> None:
        assert hash_token("token-a") != hash_token("token-b")

    def test_idempotency_key_names_the_invitation_and_its_version(self) -> None:
        assert idempotency_key(42, 3) == "invitation/42/3"


@pytest.mark.unit
class TestValues:
    def test_statuses_are_what_the_database_stores(self) -> None:
        assert [s.value for s in InvitationStatus] == ["pending", "accepted", "revoked"]

    def test_the_only_scope_is_the_workspace(self) -> None:
        assert [s.value for s in InvitationScope] == ["workspace"]


_OWNER = InvitationQuota(5, 20)
_WORKSPACE = InvitationQuota(10, 40)


def _counts(**overrides: int) -> InvitationSendCounts:
    fields = {"owner_hour": 0, "owner_day": 0, "workspace_hour": 0, "workspace_day": 0}
    fields.update(overrides)
    return InvitationSendCounts(**fields)


@pytest.mark.unit
class TestQuota:
    def test_allows_a_send_inside_both_caps(self) -> None:
        assert quota_exceeded(_counts(), _OWNER, _WORKSPACE) is False
        assert (
            quota_exceeded(
                _counts(owner_hour=4, owner_day=19, workspace_hour=9, workspace_day=39),
                _OWNER,
                _WORKSPACE,
            )
            is False
        )

    @pytest.mark.parametrize(
        "field", ["owner_hour", "owner_day", "workspace_hour", "workspace_day"]
    )
    def test_refuses_at_each_cap(self, field: str) -> None:
        caps = {"owner_hour": 5, "owner_day": 20, "workspace_hour": 10, "workspace_day": 40}
        assert quota_exceeded(_counts(**{field: caps[field]}), _OWNER, _WORKSPACE) is True
