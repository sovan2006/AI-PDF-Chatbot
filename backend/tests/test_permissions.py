import pytest

from app.security.permissions import WorkspacePermission, has_permission


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        (
            "owner",
            {
                "workspace:view",
                "workspace:rename",
                "workspace:delete",
                "members:view",
                "members:manage",
                "documents:read",
                "documents:upload",
                "documents:delete",
            },
        ),
        (
            "admin",
            {
                "workspace:view",
                "workspace:rename",
                "members:view",
                "documents:read",
                "documents:upload",
                "documents:delete",
            },
        ),
        (
            "member",
            {
                "workspace:view",
                "documents:read",
                "documents:upload",
            },
        ),
        (
            "viewer",
            {
                "workspace:view",
                "documents:read",
            },
        ),
    ],
)
def test_permission_matrix(role, expected):
    actual = {
        permission.value
        for permission in WorkspacePermission
        if has_permission(role, permission)
    }

    assert actual == expected


def test_unknown_role_denied():
    assert not has_permission(
        "superadmin",
        WorkspacePermission.DELETE_WORKSPACE,
    )
