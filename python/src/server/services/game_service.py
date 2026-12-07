from typing import TypedDict, cast

from supabase import Client

from ..repositories.base_repository import BaseRepository


class GameSaveDataDTO(TypedDict, total=False):
    funds: int
    reputation: int
    unlocked_endings: list[str]
    unlocked_equipment: list[str]
    streak_count: int
    last_daily_date: str
    best_turns: int
    bgm_volume: float
    sfx_volume: float
    is_muted: bool


class GameSaveResultDTO(TypedDict):
    user_id: str
    save_data: GameSaveDataDTO
    updated_at: str


class GameService(BaseRepository):
    def __init__(self, supabase_client: Client | None = None) -> None:
        super().__init__(supabase_client)

    async def save_game(self, user_id: str, save_data: GameSaveDataDTO) -> GameSaveResultDTO:
        query = self.supabase_client.table("user_game_saves").upsert({
            "user_id": user_id,
            "save_data": save_data,
            "updated_at": "now()",
        })
        success, res = await self.execute_query_async(query, "Failed to save game state", require_data=True)
        if not success or not res.get("data"):
            raise ValueError("Failed to save game state.")
        return cast(GameSaveResultDTO, res["data"][0])

    async def load_game(self, user_id: str) -> GameSaveDataDTO | None:
        query = self.supabase_client.table("user_game_saves").select("save_data").eq("user_id", user_id)
        success, res = await self.execute_query_async(query, "Failed to load game state")
        if not success:
            raise ValueError("Failed to load game state.")

        data = res.get("data", [])
        if not data:
            return None

        return cast(GameSaveDataDTO, data[0].get("save_data"))


game_service = GameService()
