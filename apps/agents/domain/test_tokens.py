import hashlib

import pytest

from apps.agents.domain.tokens import (
    OAUTH_ACCESS_SCHEME,
    OAUTH_REFRESH_SCHEME,
    TOKEN_SCHEME,
    IssuedToken,
    hash_token,
    is_oauth_access_token,
    is_static_token,
    issue_token,
    mask_token,
    oauth_access_token,
    oauth_refresh_token,
)


@pytest.mark.unit
class TestIssueToken:
    def test_builds_the_raw_token_its_prefix_and_its_hash(self) -> None:
        assert issue_token("s3cret-part-xyz") == IssuedToken(
            raw="sym_s3cret-part-xyz",
            prefix="sym_s3cret",
            token_hash=hashlib.sha256(b"sym_s3cret-part-xyz").hexdigest(),
        )

    def test_hash_never_contains_the_raw_token(self) -> None:
        issued = issue_token("s3cret-part-xyz")

        assert "s3cret-part-xyz" not in issued.token_hash


@pytest.mark.unit
class TestHashToken:
    def test_matches_the_hash_stored_at_issue(self) -> None:
        issued = issue_token("s3cret-part")

        assert hash_token(issued.raw) == issued.token_hash

    def test_differs_for_a_different_token(self) -> None:
        assert hash_token("sym_a") != hash_token("sym_b")


@pytest.mark.unit
class TestMaskToken:
    def test_keeps_the_prefix_and_hides_the_rest(self) -> None:
        assert mask_token("sym_s3cret-part-xyz") == "sym_s3cret••••••••••••"

    def test_never_contains_the_secret_part(self) -> None:
        assert "-part-xyz" not in mask_token("sym_s3cret-part-xyz")


@pytest.mark.unit
class TestOAuthTokens:
    """K107: OAuth tokens carry their own schemes, so /mcp tells them from a
    `sym_` token by the prefix alone and a leaked one is recognizable."""

    def test_an_access_token_is_the_secret_after_its_scheme(self) -> None:
        assert oauth_access_token("abc") == "symo_abc"

    def test_a_refresh_token_has_another_scheme(self) -> None:
        assert oauth_refresh_token("abc") == "symr_abc"

    def test_only_an_access_token_is_routed_to_oauth(self) -> None:
        assert is_oauth_access_token(oauth_access_token("abc")) is True
        assert is_oauth_access_token(oauth_refresh_token("abc")) is False
        assert is_oauth_access_token(issue_token("abc").raw) is False


@pytest.mark.unit
class TestSchemes:
    """K116.2: the Symban schemes. The old kanban.ia ones (kia_, kiao_, kior_)
    are not accepted any more."""

    def test_the_schemes_are_the_symban_ones(self) -> None:
        assert (TOKEN_SCHEME, OAUTH_ACCESS_SCHEME, OAUTH_REFRESH_SCHEME) == (
            "sym_",
            "symo_",
            "symr_",
        )

    def test_no_scheme_is_a_prefix_of_another(self) -> None:
        # Routing is by prefix: `sym_` must not swallow `symo_`/`symr_` tokens.
        schemes = [TOKEN_SCHEME, OAUTH_ACCESS_SCHEME, OAUTH_REFRESH_SCHEME]
        overlapping = [(a, b) for a in schemes for b in schemes if a != b and b.startswith(a)]

        assert overlapping == []

    def test_only_a_sym_token_is_a_static_token(self) -> None:
        assert is_static_token(issue_token("abc").raw) is True
        assert is_static_token(oauth_access_token("abc")) is False
        assert is_static_token(oauth_refresh_token("abc")) is False

    @pytest.mark.parametrize("raw", ["kia_abc", "kiao_abc", "kior_abc"])
    def test_an_old_scheme_is_neither_static_nor_oauth(self, raw: str) -> None:
        assert (is_static_token(raw), is_oauth_access_token(raw)) == (False, False)
