from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="VOCAB_", extra="ignore")

    database_url: str = "sqlite:///./data/vocab.db"
    data_dir: str = "./data"

    # 版本对齐：插件每次进页面都会比一次，落后就提示去 chrome://extensions 重新加载
    app_version: str = "0.6.0"
    min_extension_version: str = "0.4.0"          # 低于它就直接拦下学习（协议可能不兼容）
    recommended_extension_version: str = "0.6.0"  # 低于它只提示，不拦

    # 火山引擎方舟（Ark）OpenAI 兼容接口
    llm_base_url: str = "https://ark.cn-beijing.volces.com/api/v3"
    llm_api_key: str = ""

    # 文本模型：学习计划规划、台词分析、ReAct 推理、主对话
    chat_model: str = "deepseek-v4-1-flash-261017"
    # 音频理解模型：跟读转写与发音/翻译判断
    audio_model: str = "doubao-seed-2-1-lite-260915"
    # 兼容旧字段
    llm_model: str = "deepseek-v4-1-flash-261017"

    # 跟读学习 Agent（多轮）：填了 agent_id 就走 /bots/chat/completions
    agent_id: str = ""
    agent_env_id: str = ""
    agent_base_url: str = ""
    agent_api_key: str = ""
    agent_history_turns: int = 6
    # MA 会话一轮的超时（含沙箱冷启动）
    agent_timeout_seconds: float = 45.0

    # 字幕检索 Agent：主字幕源找不到可用 SRT 时，让它去公开字幕站点找候选直链
    subtitle_agent_id: str = ""
    subtitle_agent_env_id: str = ""
    # 这个 agent 要在网上真的翻字幕站，比教练 agent 慢，给足 150s；
    # 只在主字幕源失败时才会走到这里，属于一次性兜底。
    subtitle_agent_timeout_seconds: float = 210.0

    llm_timeout_seconds: float = 60.0
    llm_enabled: bool = False

    # 中文释义语音合成（方舟 /audio/speech）
    tts_model: str = "doubao-seed-tts"
    tts_voice: str = "zh_female_vv_uranus_bigtts"
    tts_format: str = "mp3"

    # 跟读判定通过线（0-100）
    pass_score: int = 70

    # 字幕源（公开 API，仅用于语言学习）
    subtitle_api_base: str = "https://api.thesubtitledb.org"
    subtitle_dir: str = "./subtitles"

    # 对齐用的语音识别引擎：auto = 本地 whisper → 方舟音频模型（分块）→ 火山 flash
    #   whisper：faster-whisper 本地跑，词级时间戳，装了就优先用，不消耗额度
    #   ark：复用已有的方舟音频模型，按静音切块转写，时间戳精度到块内按字数摊
    #   volc：火山录音文件极速识别（需要开通 volc.bigasr.auc_turbo 权限）
    asr_engine: str = "auto"
    # 对齐只需要「词对不对得上」，tiny.en 够用且快一倍；要更准可换 base.en / small.en
    whisper_model: str = "tiny.en"
    whisper_compute_type: str = "int8"
    whisper_device: str = "auto"
    whisper_beam_size: int = 1
    # ffmpeg 路径；留空则自动找 PATH / imageio-ffmpeg 自带的二进制
    ffmpeg_path: str = ""
    ark_asr_chunk_seconds: float = 20.0
    ark_asr_max_chunks: int = 24

    # 火山录音文件极速识别（字幕音频对齐用）：新版控制台一个 App Key 即可，
    # 旧版控制台才需要 app id + access key 两个头
    speech_base_url: str = "https://openspeech.bytedance.com"
    speech_api_key: str = ""
    speech_app_id: str = ""
    speech_access_key: str = ""
    speech_resource_id: str = "volc.bigasr.auc_turbo"
    speech_timeout_seconds: float = 180.0

    # 对齐判定：锚点少于这个数不敢改时间轴；置信度高于该值才算「校准成功」
    align_min_anchors: int = 12
    align_good_confidence: float = 0.8

    # self-host worker
    worker_enabled: bool = True


settings = Settings()
