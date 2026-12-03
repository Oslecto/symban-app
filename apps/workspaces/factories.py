import factory
from django.contrib.auth.models import User

from apps.agents.domain.actors import Actor
from apps.workspaces.domain.entities import Role
from apps.workspaces.models import Membership, Team, TeamMember, Workspace

# The type parameter makes `XFactory.create(...)` return the model for mypy;
# tests call `.create()` rather than `XFactory()`, whose `__new__` is untyped.


class UserFactory(factory.django.DjangoModelFactory[User]):
    class Meta:
        model = User

    username = factory.Sequence(lambda n: f"person{n}")
    first_name = ""
    last_name = ""


class WorkspaceFactory(factory.django.DjangoModelFactory[Workspace]):
    class Meta:
        model = Workspace

    name = factory.Sequence(lambda n: f"Workspace {n}")


class MembershipFactory(factory.django.DjangoModelFactory[Membership]):
    class Meta:
        model = Membership

    user = factory.SubFactory(UserFactory)
    workspace = factory.SubFactory(WorkspaceFactory)
    # Least privilege, named explicitly, as every insert does: a test that
    # needs an owner says so.
    role = Role.MEMBER


class TeamFactory(factory.django.DjangoModelFactory[Team]):
    """A team (K398). Until the Teams page creates them (K398.3), tests do."""

    class Meta:
        model = Team

    workspace = factory.SubFactory(WorkspaceFactory)
    name = factory.Sequence(lambda n: f"Team {n}")


class TeamMemberFactory(factory.django.DjangoModelFactory[TeamMember]):
    class Meta:
        model = TeamMember

    team = factory.SubFactory(TeamFactory)
    person = factory.SubFactory(UserFactory)


def a_person() -> Actor:
    """A new person as the actor of a use case, for tests where who acts
    does not matter. A real user: the timeline's foreign key is checked
    when the test ends."""
    return Actor.person(UserFactory.create().pk)
