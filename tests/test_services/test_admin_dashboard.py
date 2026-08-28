import uuid
from types import SimpleNamespace

import pytest

from src.db.enums import AudioJobStatus, MeetingStatus, UserRole
from src.db.models import AgentInvocation, AudioJob, Meeting, User
from src.services import admin_service, agent_telemetry_service
from src.services.agent_telemetry_service import (
    AGENT_CATALOG,
    agent_user_context,
    invoke_agent_llm,
    resolve_agent_key,
)


def test_dashboard_reports_agent_inventory_and_calls(db_session):
    db_session.add_all(
        [
            AgentInvocation(agent_key="analyst", success=True),
            AgentInvocation(agent_key="analyst", success=False),
            AgentInvocation(agent_key="critic", success=True),
        ]
    )
    db_session.commit()

    dashboard = admin_service.get_dashboard(db_session)
    usage = {item.key: item for item in dashboard.agent_usage}

    assert dashboard.total_agents == len(AGENT_CATALOG)
    assert dashboard.total_agent_calls == 3
    assert usage["analyst"].count == 2
    assert usage["analyst"].failed_count == 1
    assert usage["critic"].count == 1
    assert usage["curator"].count == 0


def test_agent_aliases_are_normalized():
    assert resolve_agent_key("FactExtractor/block-01") == "fact_extractor"
    assert resolve_agent_key("Analyst (reduce)") == "analyst"
    assert resolve_agent_key("ChatRAG") == "chat_rag"


def test_user_activity_aggregates_files_meetings_agents_and_tokens(db_session):
    user = User(
        email="activity@example.com",
        full_name="Activity User",
        role=UserRole.USER,
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    db_session.add_all(
        [
            AudioJob(
                user_id=user.id,
                title="File one",
                status=AudioJobStatus.PENDING,
                source_object_key=f"audio/{user.id}/one.mp3",
                file_size_bytes=2048,
            ),
            Meeting(
                host_id=user.id,
                title="Meeting one",
                room_name=f"ROOM-{uuid.uuid4()}",
                status=MeetingStatus.SCHEDULED,
            ),
            AgentInvocation(
                user_id=user.id,
                agent_key="analyst",
                success=True,
                input_tokens=120,
                output_tokens=30,
            ),
            AgentInvocation(
                user_id=user.id,
                agent_key="analyst",
                success=False,
                input_tokens=80,
                output_tokens=0,
            ),
        ]
    )
    db_session.commit()

    activity = admin_service.get_user_activity(db_session, user.id)

    assert activity.total_files == 1
    assert activity.total_storage_bytes == 2048
    assert activity.meetings_hosted == 1
    assert activity.total_meetings == 1
    assert activity.total_agent_calls == 2
    assert activity.total_input_tokens == 200
    assert activity.total_output_tokens == 30
    assert activity.total_tokens == 230
    assert activity.agent_usage[0].key == "analyst"
    assert activity.agent_usage[0].failed_count == 1


@pytest.mark.asyncio
async def test_agent_invocation_captures_user_and_provider_tokens(monkeypatch):
    user_id = uuid.uuid4()
    captured: dict = {}

    def capture(agent_key, success, **details):
        captured.update(agent_key=agent_key, success=success, **details)

    monkeypatch.setattr(
        agent_telemetry_service,
        "record_agent_invocation",
        capture,
    )

    class FakeLlm:
        async def ainvoke(self, _prompt, *, config):
            config["callbacks"][0].on_llm_end(
                SimpleNamespace(
                    llm_output={
                        "token_usage": {
                            "prompt_tokens": 42,
                            "completion_tokens": 11,
                        }
                    },
                    generations=[],
                )
            )
            return "ok"

    with agent_user_context(user_id):
        result = await invoke_agent_llm(
            FakeLlm(),
            "prompt",
            agent_name="Analyst",
        )

    assert result == "ok"
    assert captured == {
        "agent_key": "analyst",
        "success": True,
        "user_id": user_id,
        "input_tokens": 42,
        "output_tokens": 11,
    }
