# 明星立牌工作台

版本：gallery-20261126-navigation（2026-11-27 发布）。

1. 安装 Python 3.10 或更高版本，双击 `安装.cmd`，也可执行 `python setup.py`。
2. 双击 `启动工作台.vbs`，打开 http://127.0.0.1:8796/。若端口已被占用，可在 `config.json` 修改 `port`。
3. 在本机 `config.json` 填入自己的通道地址，在从 `.env.example` 复制的 `.env` 填入密钥。通道 3 用 `endpoint`，通道 4 和 5 分别用 `channel4_endpoint`、`channel5_endpoint`。通道 5 默认使用 Apimart 兼容协议和 `IMG4_API_KEY`。若使用星启兼容协议，设置 `channel5_provider` 为 `xingqi` 并填写 `CHANNEL5_API_KEY`。若通道 3 需要本地客户端，用 `IMAGE2_BIN` 指向自行安装的可执行文件。
4. 抠图需执行 `python setup.py --matting` 安装依赖，并将自行取得的 `BiRefNet_HR-matting.onnx` 放到 `runtime/matting`。Live Photo 功能另需 FFmpeg、Node 和 `tools/livecanvas-engine` 的 npm 依赖。可选的可见文字处理工具通过 `VISIBLE_MARKS_HOME` 指定。

工作台界面、姿势库、任务中心及成品库可在空配置下打开。公开包提供风格占位封面；使用需要第二张参考图的风格时，把有权使用的素材保存为对应 `styles/<风格 ID>/reference.png`，刷新页面后即可显示该风格。历史任务、作品、账号信息和 API 配置需留在本机。
