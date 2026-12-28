"""contributes.agents: every agent's prompt file and config exist, and the profile exposes only av_* tools."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
M = json.loads((ROOT / "aw-app.json").read_text())
AG = M["contributes"]["agents"]
CONFIGS = {c["slug"]: c for c in AG["agent_configs"]}
SKILLS = {s["id"] for s in M["contributes"]["skills"]}


def test_permission_declared():
    assert "agents:contribute" in M["permissions"]


def test_profile_exposes_exactly_the_av_tools():
    prof = M["contributes"]["mcp"]["profiles"]["audio-video-tools"]
    assert prof["upstreams"] == ["audio-video-tools"]
    assert sorted(prof["tools_allow"]) == sorted(M["contributes"]["mcp"]["provides"])
    assert all(t.startswith("av_") for t in prof["tools_allow"])


def test_config_scoped_to_profile_and_workspace_only():
    cfg = CONFIGS["audio-video-tools-config"]
    assert cfg["mcp_servers"] == [{"name": "audio-video-tools", "server": "aw-gateway", "profile": "audio-video-tools"}]
    assert cfg["permissions"]["workspace_access"] is True
    blob = json.dumps(cfg).lower()
    assert "github" not in json.dumps(cfg["permissions"]).lower() and "docker" not in json.dumps(cfg["permissions"]).lower()
    assert "bearer" not in blob and "token" not in blob and "http" not in blob


def test_agents_reference_existing_prompts_configs_and_skills():
    slugs = {a["slug"] for a in AG["agents"]}
    assert slugs == {"audio-video", "audio-video-matting", "audio-video-veo"}
    for a in AG["agents"]:
        assert a["agent_config_slug"] in CONFIGS
        assert a["workspace"] == "aw"
        assert (ROOT / a["system_prompt_file"]).is_file()
        assert set(a["skill_slugs"]) == SKILLS
        text = (ROOT / a["system_prompt_file"]).read_text()
        assert "aw-audio-video-tools" in text and "aw-google-flow" in text


def test_matting_prompt_recommends_rvm_modnet_on_original():
    t = (ROOT / "prompts/audio-video-matting.md").read_text()
    assert "RVM" in t and "MODNet" in t and "ORIGINAL" in t and "user picks" in t


def test_veo_tools_are_in_manifest_and_profile():
    veo = {"av_veo_generate", "av_veo_status", "av_veo_download"}
    assert veo <= set(M["contributes"]["mcp"]["provides"])
    assert veo <= set(M["contributes"]["mcp"]["profiles"]["audio-video-tools"]["tools_allow"])
    assert "secrets:own" in M["permissions"]


def test_veo_agent_wired_with_both_skills_and_no_credential_in_prompt():
    agent = next(a for a in AG["agents"] if a["slug"] == "audio-video-veo")
    assert agent["agent_config_slug"] == "audio-video-tools-config"
    assert set(agent["skill_slugs"]) == {"aw-audio-video-tools", "aw-google-flow"}
    text = (ROOT / agent["system_prompt_file"]).read_text()
    assert "credential_not_configured" in text and "av_veo_generate" in text


def test_veo_config_fields_and_secret_marked():
    props = M["config_schema"]["properties"]
    assert props["gemini_api_key"]["x-secret"] is True and "default" not in props["gemini_api_key"]
    assert props["gemini_api_key_secret"]["default"] == "gemini_api_key"
    assert props["veo_model"]["default"].startswith("veo-")


def test_readme_documents_the_veo_route_and_naming():
    r = (ROOT / "README.md").read_text()
    assert "audio-video-<model>" in r and "audio-video-veo" in r and "av_veo_generate" in r
