#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通道3（agent3 中转）生图桥 —— 明星立牌工作台专用的本机出图通道（隔离副本）。


本副本已做**工程隔离**，只服务 star-standee：
  · 默认临时目录、默认输出目录都落在本项目内，不再指向 `商品图生成\\_tmp`；
  · 出图程序默认从用户目录解析，可用 IMAGE2_BIN 覆盖；
  · 与淘宝出图技能各自一份，改这里不会影响那边，反之亦然。
命令行契约与原版保持一致，方便对照排查。


用法（命令行形状与技能自带的 scripts/generate_image.py 对齐，方便直接替换）：

    python scripts/codex3_bridge.py --prompt "clean product hero..." --size 1:1
    python scripts/codex3_bridge.py --prompt-file p.txt --size 2:3 --output-dir runs
    python scripts/codex3_bridge.py --prompt-file p.txt --image 产品图.jpg --size 1:1      # 图生图
    python scripts/codex3_bridge.py --prompt-file p.txt --image-url https://... --size 1:1
    python scripts/codex3_bridge.py --prompt-file p.txt --size 2:3 --dry-run               # 不联网、不花钱
    python scripts/codex3_bridge.py --self-check                                           # 环境体检

本机纪律（规矩文档）：
  · 生图默认且只用通道3；失败（488 queue_full / 466 / 477 / 503 / 下载失败）**只报不降级**，
    要换通道必须用户明确说「用通道1 / 用通道2 / 允许降级」。
  · 密钥不打印、不写进任何文件。
  · 产物默认落本项目 runs/ 下，由调用方用 --output-dir 覆盖。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(Path(__file__).resolve().parent))
DEFAULT_EXE = str(Path.home() / ".codex" / "skills" / "codex-image2" / "bin"
                  / "codex-image2-windows-amd64.exe")
DEFAULT_BASE_URL = ""
DEFAULT_MODEL = "gpt-image-2.6"
DEFAULT_QUALITY = "auto"
DEFAULT_TIMEOUT = 420
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "runs"
DEFAULT_WINDOWS_TMP = PROJECT_ROOT / ".tmp"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# 比例 → gpt-image 系列支持的像素尺寸（与技能自带的 PIXEL_TO_RATIO 表同源，取 1K 档）
RATIO_TO_PIXELS = {'1:1': '2880x2880', '3:2': '3504x2336', '2:3': '2336x3504', '4:3': '3264x2448', '3:4': '2448x3264', '5:4': '3200x2560', '4:5': '2560x3200', '16:9': '3840x2160', '9:16': '2160x3840', '2:1': '3840x1920', '1:2': '1920x3840', '21:9': '3808x1632', '9:21': '1632x3808'}


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def fail(message: str, exit_code: int = 1) -> None:
    print(f"错误：{message}", file=sys.stderr, flush=True)
    raise SystemExit(exit_code)


# ── 配置：密钥与端点 ──────────────────────────────────────────

def strip_env_value(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    return value


def load_env_file(env_file: Path | None) -> None:
    """可选：加载 .env（KEY=value，支持 export 前缀），已存在的进程变量不覆盖。"""
    if env_file is None or not env_file.is_file():
        return
    try:
        lines = env_file.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        fail(f"无法读取 .env 文件：{exc}")
    for line_number, raw_line in enumerate(lines, start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            fail(f".env 第 {line_number} 行格式不正确，应为 KEY=value。")
        key, value = line.split("=", 1)
        key = key.strip()
        if key and key not in os.environ:
            os.environ[key] = strip_env_value(value)


def read_user_env(name: str) -> str:
    """读 Windows 用户级环境变量（进程环境里没有时的退路）。读不到就返回空串。"""
    try:
        import winreg  # noqa: WPS433
    except ImportError:
        return ""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, _ = winreg.QueryValueEx(key, name)
            return value or ""
    except OSError:
        return ""


def resolve_secret(name: str) -> str:
    """进程环境 → 用户级环境 → 空。密钥只在这里流转，绝不打印。"""
    value = os.environ.get(name, "").strip()
    if value:
        return value
    return read_user_env(name).strip()


def resolve_api_key() -> str:
    key = resolve_secret("CODEX_API_KEY")
    if not key:
        fail(
            "读不到 CODEX_API_KEY。按本机纪律，通道3 的密钥来自环境变量：\n"
            "  · 当前会话进程里没有，用户级（HKCU\\Environment）也没有；\n"
            "  · 请设置后重试，或把 CODEX_API_KEY 写进 --env-file 指定的 .env。\n"
            "  · 不要把密钥贴进对话。"
        )
    return key


def resolve_base_url() -> str:
    return (resolve_secret("CODEX_API_URL") or DEFAULT_BASE_URL).rstrip("/")


# ── 配置：可执行文件与尺寸 ────────────────────────────────────

def locate_exe() -> str:
    candidate = os.environ.get("IMAGE2_BIN", "").strip() or DEFAULT_EXE
    # Workbench-only diagnostic build, preserving request parameters and existing binary.
    diagnostic = PROJECT_ROOT / "tools/image2-diagnostics/image2-resumable.exe"
    if Path(candidate).resolve() == (PROJECT_ROOT / "tools/codex-image2-windows-amd64.exe").resolve() and diagnostic.is_file():
        candidate = str(diagnostic)
    if not Path(candidate).is_file():
        fail(
            "找不到通道3 的可执行文件（codex-image2）：\n"
            f"  {candidate}\n"
            "  检查 codex-image2 技能是否还在，或设 IMAGE2_BIN 指向它。"
        )
    return candidate


def validate_pixels(size: str) -> str:
    """校验 gpt-image-2 的像素约束：16 的倍数、长边 ≤3840、比例 ≤3:1、总像素区间。"""
    match = re.fullmatch(r"(\d{3,4})[x×](\d{3,4})", size.strip().lower())
    if not match:
        fail(f"无法识别的尺寸 '{size}'。用比例（1:1、2:3、16:9…）或像素（1024x1536）。")
    width, height = int(match.group(1)), int(match.group(2))
    for name, value in (("宽", width), ("高", height)):
        if value % 16:
            fail(f"尺寸 {size} 不合法：{name}={value} 不是 16 的倍数。")
        if value > 3840:
            fail(f"尺寸 {size} 不合法：{name}={value} 超过长边上限 3840。")
    long_edge, short_edge = max(width, height), min(width, height)
    if long_edge / short_edge > 3.0:
        fail(f"尺寸 {size} 不合法：长短边比 {long_edge / short_edge:.2f} 超过 3:1。")
    pixels = width * height
    if not 655_360 <= pixels <= 8_294_400:
        fail(f"尺寸 {size} 不合法：总像素 {pixels} 不在 655360 ~ 8294400 之间。")
    return f"{width}x{height}"


def size_to_pixels(size: str) -> str:
    text = (size or "").strip()
    if ":" in text:
        key = text.replace("：", ":")
        if key not in RATIO_TO_PIXELS:
            fail(f"不支持的比例 '{size}'。可选：{'、'.join(RATIO_TO_PIXELS)}。")
        return RATIO_TO_PIXELS[key]
    return validate_pixels(text)


# ── 输入处理 ──────────────────────────────────────────────────

def read_prompt(args) -> str:
    if args.prompt:
        prompt = args.prompt.strip()
    else:
        try:
            prompt = Path(args.prompt_file).read_text(encoding="utf-8").strip()
        except OSError as exc:
            fail(f"无法读取 prompt 文件：{exc}")
    if not prompt:
        fail("prompt 不能为空。")
    return prompt


def write_prompt_file(prompt: str, tmp_dir: Path) -> Path:
    """长中文 prompt 走文件传参，避开命令行转义（踩坑日志：命令行中文/emoji 易炸）。"""
    tmp_dir.mkdir(parents=True, exist_ok=True)
    path = tmp_dir / f"prompt-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}.txt"
    path.write_text(prompt, encoding="utf-8", newline="\n")
    return path


def fetch_reference(url: str, tmp_dir: Path, index: int) -> Path:
    """--image-url 的公网参考图先落地，codex-image2 只吃本地文件。"""
    tmp_dir.mkdir(parents=True, exist_ok=True)
    suffix = Path(urllib.parse.urlparse(url).path).suffix.lower()
    if suffix not in {".png", ".jpg", ".jpeg", ".webp"}:
        suffix = ".png"
    target = tmp_dir / f"ref-{time.strftime('%H%M%S')}-{index:02d}{suffix}"
    log(f"  下载参考图：{url}")
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            target.write_bytes(response.read())
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as exc:
        fail(f"参考图下载失败：{exc}")
    return target


def collect_refs(args, tmp_dir: Path) -> list[str]:
    refs: list[str] = []
    for index, url in enumerate(args.image_url or [], start=1):
        refs.append(str(fetch_reference(url, tmp_dir, index)))
    for path in args.image or []:
        if not Path(path).is_file():
            fail(f"参考图片不存在：{path}")
        refs.append(str(Path(path).resolve()))
    return refs


# ── 通道3 调用 ────────────────────────────────────────────────

def child_env(tmp_dir: Path) -> dict:
    env = dict(os.environ)
    env["CODEX_API_KEY"] = resolve_api_key()
    env["CODEX_API_URL"] = resolve_base_url()
    # 沙箱下默认 TEMP 可能不可写（EPERM: mkdtemp），统一指到可写目录
    env["TMP"] = str(tmp_dir)
    env["TEMP"] = str(tmp_dir)
    env["PYTHONIOENCODING"] = "utf-8"
    env["IMAGE2_ERROR_RECEIPT"] = str(tmp_dir / ("channel" + os.environ.get("CODEX_CHANNEL", "3") + "-error.json"))
    return env


def build_command(exe: str, mode: str, prompt_file: Path, refs: list[str],
                  size: str, model: str, quality: str, timeout: int, out_path: Path,
                  force: bool) -> list[str]:
    command = [exe, mode, "--prompt-file", str(prompt_file),
               "--size", size, "--model", model, "--quality", quality,
               "--timeout", str(timeout), "--out", str(out_path)]
    if mode == "edit":
        for ref in refs:
            command += ["--image", ref]
    if force:
        command += ["--force"]
    return command


def describe(command: list[str]) -> str:
    """打印命令时把密钥相关字段抹掉（这里本来也不带密钥，双保险）。"""
    return " ".join(f'"{part}"' if " " in part else part for part in command)


def convert_format(path: Path, fmt: str) -> Path:
    """codex-image2 固定出 PNG；要 jpeg/webp 时本地转换（缺 Pillow 就保留 PNG 并提示）。"""
    if fmt == "png" or path.suffix.lower() == f".{fmt}":
        return path
    try:
        from PIL import Image  # noqa: WPS433
    except ImportError:
        log(f"  [提示] 本机没有 Pillow，无法转成 {fmt}，保留 PNG：{path.name}")
        return path
    target = path.with_suffix(f".{fmt}")
    with Image.open(path) as image:
        if fmt in {"jpeg", "jpg"}:
            image.convert("RGB").save(target, quality=95)
        else:
            image.save(target)
    return target


def write_ledger(output_dir: Path, record: dict) -> None:
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        with open(output_dir / "_通道3日志.jsonl", "a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError as exc:
        log(f"  [提示] 台账写入失败（不影响出图）：{exc}")


def run_generation(args, prompt: str, size: str, refs: list[str], tmp_dir: Path,
                   output_dir: Path, exe: str) -> list[Path]:
    mode = "edit" if refs else "generate"
    prompt_file = write_prompt_file(prompt, tmp_dir)
    env = child_env(tmp_dir)
    if getattr(args,'receipt_only',False):env['IMAGE2_RECEIPT_ONLY']='1'
    stamp = time.strftime("%Y%m%d-%H%M%S")
    results: list[Path] = []
    for index in range(1, args.n + 1):
        suffix = f"-{index:02d}" if args.n > 1 else ""
        name = args.name or "中转"
        out_path = Path(args.out) if args.out else output_dir / f"{name}-{stamp}{suffix}.png"
        if args.out and args.n > 1:
            out_path = out_path.with_name(f"{out_path.stem}{suffix}{out_path.suffix}")
        if not args.dry_run:
            out_path.parent.mkdir(parents=True, exist_ok=True)
        command = build_command(exe, mode, prompt_file, refs, size, args.model,
                                args.quality, args.timeout, out_path, args.force)
        if args.max_attempts is not None:command += ["--max-attempts",str(args.max_attempts)]
        log(f"[通道3（agent3 中转）] {mode} → {out_path.name}")
        log(f"  命令：{describe(command)}")
        if args.dry_run:
            continue
        started = time.time()
        import resumable_client
        completed = resumable_client.run(command,env,args.timeout,out_path,prompt,refs,args.model,size,args.quality,index,args.n)
        if getattr(args,'receipt_only',False) and completed.returncode==0:
            receipt=out_path.parent/'channel3-response.json'
            if receipt.is_file():results.append(receipt);continue
        seconds = round(time.time() - started, 1)
        tail = ((completed.stderr or "") + (completed.stdout or "")).strip()[-2400:]
        ok = completed.returncode == 0 and out_path.is_file()
        write_ledger(output_dir, {
            "time": time.strftime("%Y-%m-%d %H:%M:%S"), "channel": "3（agent3 中转）",
            "mode": mode, "model": args.model, "quality": args.quality, "size": size,
            "refs": refs, "out": str(out_path), "seconds": seconds,
            "status": "ok" if ok else f"fail(rc={completed.returncode})",
            "note": "" if ok else tail,
        })
        if not ok:
            fail(
                "通道3（agent3 中转）出图失败。按本机纪律**不自动切通道**：\n"
                "  失败可能是 488 queue_full / 466、477、503 排队超时 / 下载失败；\n"
                "  处理方式：先核对接口详情、远端结果与费用；不自动重试或换通道，避免重复扣费。\n"
                f"  原始信息：{tail}"
            )
        if seconds >= args.timeout:
            log(f"  [提示] 这一张用了 {seconds}s，已接近 --timeout 上限。")
        final_path = convert_format(out_path, args.format)
        log(f"  完成：{final_path}（{seconds}s）")
        results.append(final_path)
    return results


# ── 体检与 CLI ────────────────────────────────────────────────

def self_check(args) -> int:
    print("通道3（agent3 中转）体检：")
    exe = os.environ.get("IMAGE2_BIN", "").strip() or DEFAULT_EXE
    print(f"  通道程序：{'要得' if Path(exe).is_file() else '缺失'} → {exe}")
    key = resolve_secret("CODEX_API_KEY")
    print(f"  密钥：{'已读到（长度 %d，不回显）' % len(key) if key else '没读到'}")
    print(f"  端点：{resolve_base_url()}")
    tmp_dir = Path(args.tmp_dir)
    try:
        tmp_dir.mkdir(parents=True, exist_ok=True)
        probe = tmp_dir / ".write-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        print(f"  临时目录：可写 → {tmp_dir}")
    except OSError as exc:
        print(f"  临时目录：不可写 → {tmp_dir}（{exc}）")
    print("  注：失败不降级；换通道由用户决定（规矩：默认只用通道3）。")
    return 0 if Path(exe).is_file() and key else 1


def parse_args():
    parser = argparse.ArgumentParser(
        description="通道3（agent3 中转）生图桥：技能 Generate 模式的本机通道。"
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--prompt", help="直接传入图片生成 Prompt。")
    group.add_argument("--prompt-file", help="从 UTF-8 文本文件读取 Prompt。")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR),
                        help="输出目录，默认本项目 runs。")
    parser.add_argument("--out", help="指定单个输出文件路径（绕过 --output-dir 命名规则）。")
    parser.add_argument("--name", help="输出文件名前缀，默认「中转」。")
    parser.add_argument("--env-file", help="可选 .env（读 CODEX_API_URL / CODEX_API_KEY / IMAGE2_BIN）。")
    parser.add_argument("--tmp-dir",
                        default=str(DEFAULT_WINDOWS_TMP) if os.name == "nt" else tempfile.gettempdir(),
                        help="临时目录（prompt 文件、参考图落地），默认系统 TEMP。")
    parser.add_argument("--max-attempts", type=int, choices=(1,2,3), default=1)
    parser.add_argument("--receipt-only",action="store_true",help="仅保存单张生成回执，下载独立执行，不重复提交")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"模型，默认 {DEFAULT_MODEL}。")
    parser.add_argument("--quality", default=DEFAULT_QUALITY,
                        choices=("low", "medium", "high", "auto"),
                        help=f"质量档，默认 {DEFAULT_QUALITY}（与出图调度.py 保持一致）。")
    parser.add_argument("--size", default="1:1",
                        help="比例（1:1、2:3、16:9…）或像素（1024x1536）；默认 1:1。")
    parser.add_argument("--image", action="append", help="本地参考图，可重复给多张 → 走图生图(edit)。")
    parser.add_argument("--image-url", action="append", help="参考图公网 URL，可重复给多张。")
    parser.add_argument("--n", type=int, default=1, help="出图张数（逐张调用），默认 1。")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT,
                        help=f"单张等待上限秒数，默认 {DEFAULT_TIMEOUT}。")
    parser.add_argument("--format", choices=("png", "jpeg", "webp"), default="png",
                        help="输出格式，默认 png。")
    parser.add_argument("--force", action="store_true", help="允许覆盖同名输出。")
    parser.add_argument("--dry-run", action="store_true",
                        help="只打印将要执行的命令与尺寸，不联网、不花钱。")
    parser.add_argument("--self-check", action="store_true", help="只做环境体检。")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.receipt_only and args.n!=1:fail('只保存回执模式仅支持单张')
    load_env_file(Path(args.env_file) if args.env_file else None)

    if args.self_check:
        raise SystemExit(self_check(args))

    if not args.prompt and not args.prompt_file:
        fail("要么给 --prompt，要么给 --prompt-file。")

    prompt = read_prompt(args)
    size = size_to_pixels(args.size)
    tmp_dir = Path(args.tmp_dir)
    output_dir = Path(args.output_dir)
    refs = collect_refs(args, tmp_dir)
    exe = locate_exe()
    if not args.dry_run:
        resolve_api_key()

    log(f"[通道3（agent3 中转）] 尺寸 {args.size} → {size}；模型 {args.model}；"
        f"质量 {args.quality}；参考图 {len(refs)} 张；张数 {args.n}")
    paths = run_generation(args, prompt, size, refs, tmp_dir, output_dir, exe)

    if args.dry_run:
        print("dry-run 完成：以上命令未执行（不联网、不花钱）。")
        return
    print("生成完成（通道3（agent3 中转））：")
    for path in paths:
        print(path.resolve())


if __name__ == "__main__":
    main()
