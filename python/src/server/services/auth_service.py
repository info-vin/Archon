from typing import Any, NotRequired, TypedDict, cast

from supabase import Client

from src.server.repositories.base_repository import BaseRepository

from ..config.logfire_config import (
    build_safe_exc_info,
    extract_safe_error_meta,
    get_logger,
)
from ..utils import get_supabase_client

logger = get_logger(__name__)


class UserProfileDictDTO(TypedDict):
    id: str
    employeeId: NotRequired[str | None]
    name: str
    email: str
    department: NotRequired[str | None]
    position: NotRequired[str | None]
    status: NotRequired[str | None]
    role: NotRequired[str | None]
    avatar: NotRequired[str | None]
    permission_overrides: NotRequired[dict[str, Any] | None]
    tenant_id: NotRequired[str | None]
    created_at: NotRequired[str | None]
    updated_at: NotRequired[str | None]


class UserProfileUpdateDTO(TypedDict, total=False):
    employeeId: str | None
    name: str
    email: str
    department: str | None
    position: str | None
    status: str
    role: str
    avatar: str | None
    permission_overrides: dict[str, Any] | None
    tenant_id: str | None


class AuthService(BaseRepository):
    def __init__(self, supabase_client: Client | None = None) -> None:
        super().__init__(supabase_client or get_supabase_client())

    def get_all_users(self) -> list[UserProfileDictDTO]:
        """
        Lists all users from the profiles table.
        Returns a list of profile dicts with runtime type guards.
        """
        query = self.supabase_client.table("profiles").select("*")  # 合法
        success, res = self.execute_query(query, "Error fetching users", require_data=False)
        if success and isinstance(res, dict) and isinstance(res.get("data"), list):
            raw_data = res["data"]
            return [cast(UserProfileDictDTO, item) for item in raw_data if isinstance(item, dict)]
        return []

    def register_user(self, email: str, password: str, name: str, role: str = "employee") -> UserProfileDictDTO:
        """
        Registers a new user in Supabase Auth and creates a profile.
        """
        return self.create_user_by_admin(email, password, name, role)

    def create_user_by_admin(
        self, email: str, password: str, name: str, role: str = "employee", status: str = "active"
    ) -> UserProfileDictDTO:
        """
        Creates a user via admin privileges.
        """
        from gotrue.types import AdminUserAttributes

        try:
            # 1. Create Auth User via Admin API
            attributes: AdminUserAttributes = {
                "email": email,
                "password": password,
                "email_confirm": True,
                "user_metadata": {"name": name, "role": role},
            }

            user_response = self.supabase_client.auth.admin.create_user(attributes)
            if not user_response.user:
                raise ValueError("Auth creation failed")

            user_id = user_response.user.id

            # 2. Create Profile
            profile_data: UserProfileDictDTO = {
                "id": user_id,
                "email": email,
                "name": name,
                "role": role,
                "status": status,
                "avatar": f"https://i.pravatar.cc/150?u={user_id}",
            }

            query = self.supabase_client.table("profiles").upsert(profile_data)  # 合法
            success, _ = self.execute_query(query, f"Error creating profile for {user_id}", require_data=False)
            if not success:
                raise RuntimeError("Failed to persist admin user profile")
            return profile_data
        except Exception as exc:
            error_type, error_code = extract_safe_error_meta(exc)
            logger.error(
                "Admin user creation failed: error_type=%s error_code=%s",
                error_type,
                error_code,
                exc_info=build_safe_exc_info(
                    exc,
                    summary=f"operation=create_user_by_admin error_type={error_type} error_code={error_code}",
                ),
            )
            raise

    def update_user_email(self, user_id: str, new_email: str) -> None:
        """
        Updates user email via Admin API.
        """
        try:
            logger.info(f"Updating email for {user_id} to {new_email}")

            # 1. Update Auth
            self.supabase_client.auth.admin.update_user_by_id(user_id, {"email": new_email})

            # 2. Update Profile
            query = self.supabase_client.table("profiles").update({"email": new_email}).eq("id", user_id)  # 合法
            self.execute_query(query, f"Error updating email in profile for {user_id}", require_data=False)

        except Exception as e:
            logger.error(f"Error updating email: {e}", exc_info=True)
            raise e

    def update_user_by_admin(
        self, user_id: str, updates: UserProfileUpdateDTO | dict[str, Any]
    ) -> UserProfileDictDTO:
        """
        Updates a user's role, status, or permissions as an Admin.
        """
        try:
            logger.info(f"Admin updating user {user_id}: {updates.keys()}")

            # 1. Sync Role to Auth User Metadata if it changed
            if "role" in updates and updates["role"] is not None:
                self.supabase_client.auth.admin.update_user_by_id(user_id, {"user_metadata": {"role": updates["role"]}})

            # 2. Update Profile table
            query = self.supabase_client.table("profiles").update(updates).eq("id", user_id)  # 合法
            success, res = self.execute_query(query, f"Failed to update profile for {user_id}", require_data=False)

            if success and isinstance(res, dict):
                data = res.get("data")
                if isinstance(data, list) and len(data) > 0 and isinstance(data[0], dict):
                    return cast(UserProfileDictDTO, data[0])

            raise ValueError(f"Failed to update profile for {user_id}")

        except Exception as e:
            logger.error(f"Error updating user by admin: {e}", exc_info=True)
            raise e
