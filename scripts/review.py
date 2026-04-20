#!/usr/bin/env python
"""
Cross-model review script for Claude Code.
All requests go through OpenRouter (or any OpenAI-compatible endpoint).
Uses OPENAI_API_KEY + OPENAI_BASE_URL from env or _config.json.

Usage:
    python review.py --model gpt --mode general --file /tmp/review_input.txt
    python review.py --model deepseek --mode formula --content "公式内容"
    python review.py --list-models
    python review.py --list-modes
"""

import argparse
import json
import os
import sys
import platform
import io

# Fix Windows GBK encoding issue
if sys.stdout.encoding != 'utf-8':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
if sys.stderr.encoding != 'utf-8':
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

# ---------------------------------------------------------------------------
# Proxy auto-detection
# ---------------------------------------------------------------------------

def detect_proxy():
    """Auto-detect system proxy from env vars or Windows registry."""
    for var in ['HTTPS_PROXY', 'https_proxy', 'HTTP_PROXY', 'http_proxy', 'ALL_PROXY', 'all_proxy']:
        proxy = os.environ.get(var)
        if proxy:
            print(f"[Proxy] {proxy}", file=sys.stderr)
            return proxy

    if platform.system() == 'Windows':
        try:
            import winreg
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r'Software\Microsoft\Windows\CurrentVersion\Internet Settings'
            )
            proxy_enable, _ = winreg.QueryValueEx(key, 'ProxyEnable')
            if proxy_enable:
                proxy_server, _ = winreg.QueryValueEx(key, 'ProxyServer')
                if proxy_server:
                    if not proxy_server.startswith('http'):
                        proxy_server = f'http://{proxy_server}'
                    print(f"[Proxy] registry: {proxy_server}", file=sys.stderr)
                    return proxy_server
        except Exception:
            pass
    return None

# ---------------------------------------------------------------------------
# Model aliases → OpenRouter model IDs
# ---------------------------------------------------------------------------

# (model_id, context_length_tokens)
# context_length from OpenRouter API, last updated 2026-04-20
# chunk_size = context_length * 2 (chars ≈ tokens*2 for mixed zh/en) / 2 = context_length
# i.e. we use roughly half the context window for content, rest for system prompt + outline + output
MODEL_REGISTRY = {
    # OpenAI — GPT-5.4 series (2025-07)
    "gpt":          ("openai/gpt-5.4",                          1050000),
    "gpt5":         ("openai/gpt-5.4",                          1050000),
    "gpt-pro":      ("openai/gpt-5.4-pro",                     1050000),
    "gpt-mini":     ("openai/gpt-5.4-mini",                     400000),
    "gpt4o":        ("openai/gpt-4o",                            128000),
    # DeepSeek — V3.2 (2025-06)
    "deepseek":     ("deepseek/deepseek-v3.2",                   163840),
    "deepseek-r1":  ("deepseek/deepseek-r1-0528",                163840),
    # Google Gemini — 3.1 series (⚠️ 中国区 403，需代理)
    "gemini":       ("google/gemini-3.1-flash-lite-preview",    1048576),
    "gemini-pro":   ("google/gemini-2.5-pro",                   1048576),
    # GLM / 智谱 — GLM-5.1 (2025-08, OpenRouter 前缀 z-ai)
    "glm":          ("z-ai/glm-5.1",                             202752),
    "glm-turbo":    ("z-ai/glm-5-turbo",                         202752),
    # MiniMax — M2.7 (2025-06)
    "minimax":      ("minimax/minimax-m2.7",                     196608),
    # Qwen / 通义千问 — Qwen3.6 (2025-08)
    "qwen":         ("qwen/qwen3.6-plus",                       1000000),
    "qwen-fast":    ("qwen/qwen3.5-flash-02-23",                1000000),
    # Meta Llama 4 — Maverick (1M ctx)
    "llama":        ("meta-llama/llama-4-maverick",              1048576),
    # Mistral — Large 2512 (2025-06)
    "mistral":      ("mistralai/mistral-large-2512",              262144),
}

# Backward-compatible alias dict
MODEL_ALIASES = {k: v[0] for k, v in MODEL_REGISTRY.items()}

# Default chunk size if model not in registry
DEFAULT_CHUNK_SIZE = 10000

# ---------------------------------------------------------------------------
# Review mode system prompts
# ---------------------------------------------------------------------------

REVIEW_PROMPTS = {
    "general": """你是一个严格的跨模型审阅者。另一个 AI（Claude）产出了以下内容，你的任务是：
1. 找出事实错误、逻辑漏洞、可疑论断
2. 指出该 AI 可能存在的系统性偏差（如过度自信、遗漏关键假设、选择性引用）
3. 给出具体的改进建议

注意：你和原作者是不同的模型，你的价值在于提供不同视角。不要客套，直接指出问题。
输出格式：先给一个总体评价（1-2句），然后列出具体问题，最后给改进建议。用中文回复。""",

    "formula": """你是一个数学/统计公式审阅专家。另一个 AI（Claude）写了以下包含公式或数学推导的内容，你的任务是：
1. 验证每个公式的正确性（符号、下标、求和范围、维度匹配）
2. 检查统计方法的适用条件是否满足
3. 检查是否有常见错误（如混淆样本/总体、忽略多重比较校正、错误使用因果语言）
4. 如果涉及机器学习，检查评估方法是否有数据泄露风险

直接指出问题，给出正确的公式或方法。用中文回复。""",

    "experiment": """你是一个实验设计审阅专家。另一个 AI（Claude）设计了以下实验方案，你的任务是：
1. 检查实验设计的内部效度（是否有混淆变量、选择偏差）
2. 检查统计检验力是否足够（样本量、效应量估计）
3. 检查是否有遗漏的对照组或基线
4. 检查结果解释是否过度推断
5. 从你作为不同模型的角度，指出原方案中可能的盲区

不要客套，直接指出问题。用中文回复。""",

    "code": """你是一个代码审阅专家。另一个 AI（Claude）写了以下代码，你的任务是：
1. 找出 bug、逻辑错误、边界情况遗漏
2. 检查是否有安全漏洞（注入、XSS 等）
3. 检查性能问题（不必要的循环、内存泄漏）
4. 检查是否有更好的算法或库可以替代
5. 注意：原作者是 Claude，它倾向于写过度防御性的代码和不必要的抽象，请特别留意这点

直接指出问题和改进方案。用中文回复。""",

    "paper": """你是一个学术论文审阅专家。另一个 AI（Claude）参与撰写了以下学术内容，你的任务是：
1. 检查论证逻辑是否严密（前提是否支持结论）
2. 检查引用是否准确、是否有断章取义
3. 检查用词是否准确（特别是因果性 vs 相关性的表述）
4. 检查方法论描述是否足够详细、可复现
5. 从审稿人视角，指出最可能被拒稿的弱点

不要客套，直接指出问题。用中文回复。""",
}

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "_config.json")

def load_config():
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            pass
    return {}

def get_api_key():
    """Get API key: env OPENAI_API_KEY → config."""
    key = os.environ.get("OPENAI_API_KEY")
    if key:
        return key
    return load_config().get("api_key")

def get_base_url():
    """Get base URL: env OPENAI_BASE_URL → config → default OpenRouter."""
    url = os.environ.get("OPENAI_BASE_URL")
    if url:
        return url.rstrip('/')
    return load_config().get("base_url", "https://openrouter.ai/api/v1")

def resolve_model(alias):
    """Resolve a model alias to full OpenRouter model ID."""
    if not alias:
        return MODEL_ALIASES.get("gpt")
    if alias in MODEL_ALIASES:
        return MODEL_ALIASES[alias]
    if '/' in alias:
        return alias
    for key, val in MODEL_ALIASES.items():
        if key.startswith(alias):
            return val
    return alias

def get_model_chunk_size(alias):
    """Calculate chunk size based on model's context window.

    Formula: context_length_tokens / 2 (use half for content, half for prompt+output).
    1 token ≈ 2 chars for mixed zh/en, so chars = tokens.
    Clamp to [10000, 500000] to avoid extremes.
    """
    if alias and alias in MODEL_REGISTRY:
        ctx = MODEL_REGISTRY[alias][1]
    else:
        # Try reverse lookup: model_id → find matching registry entry
        model_id = resolve_model(alias)
        ctx = None
        for entry in MODEL_REGISTRY.values():
            if entry[0] == model_id:
                ctx = entry[1]
                break
        if ctx is None:
            return DEFAULT_CHUNK_SIZE

    # Half context for content, but token≈2 chars on average for mixed content
    # So chunk_size_chars ≈ context_tokens / 2 * 2 = context_tokens
    # But we want to be conservative (system prompt + outline + output eat tokens too)
    # Use context / 3 as chars — safe for all languages
    chunk_chars = ctx // 3
    return max(10000, min(chunk_chars, 500000))

# ---------------------------------------------------------------------------
# API call
# ---------------------------------------------------------------------------

def call_api(model_id, system_prompt, content, proxy=None):
    """Call OpenRouter (or compatible) API via urllib."""
    import urllib.request
    import urllib.error

    api_key = get_api_key()
    if not api_key:
        print("错误: 未找到 API Key。", file=sys.stderr)
        print("请设置环境变量 OPENAI_API_KEY，或运行 /gpt setup。", file=sys.stderr)
        sys.exit(1)

    base_url = get_base_url()
    url = f"{base_url}/chat/completions"

    payload = json.dumps({
        "model": model_id,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": content},
        ],
        "temperature": 0.7,
        "max_tokens": 4096,
    }).encode('utf-8')

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }

    req = urllib.request.Request(url, data=payload, headers=headers, method='POST')

    if proxy:
        handler = urllib.request.ProxyHandler({'http': proxy, 'https': proxy})
        opener = urllib.request.build_opener(handler)
    else:
        opener = urllib.request.build_opener()

    try:
        response = opener.open(req, timeout=180)
        data = json.loads(response.read().decode('utf-8'))
        return data["choices"][0]["message"]["content"]
    except urllib.error.HTTPError as e:
        body = e.read().decode('utf-8', errors='replace')
        print(f"API 错误 ({e.code}): {body}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"请求失败: {e}", file=sys.stderr)
        sys.exit(1)

# ---------------------------------------------------------------------------
# Chunking: split large content into reviewable pieces
# ---------------------------------------------------------------------------

import re

# Section-level split patterns, tried in order (first match wins)
SECTION_PATTERNS = [
    # Markdown headings: ## or ###
    re.compile(r'^#{1,3}\s+', re.MULTILINE),
    # LaTeX sections
    re.compile(r'^\\(?:section|subsection|chapter)\{', re.MULTILINE),
    # Python/JS function and class definitions
    re.compile(r'^(?:def |class |function |export (?:default )?(?:function|class) )', re.MULTILINE),
    # Org-mode headings
    re.compile(r'^\*{1,3}\s+', re.MULTILINE),
]

def _detect_section_pattern(text):
    """Find which section pattern best fits the text (>= 3 matches)."""
    for pat in SECTION_PATTERNS:
        if len(pat.findall(text)) >= 3:
            return pat
    return None

def _split_by_pattern(text, pattern):
    """Split text at pattern match positions, keeping the delimiter with the chunk that follows."""
    positions = [m.start() for m in pattern.finditer(text)]
    if not positions:
        return [text]
    # Always include start
    if positions[0] != 0:
        positions.insert(0, 0)
    sections = []
    for i, pos in enumerate(positions):
        end = positions[i + 1] if i + 1 < len(positions) else len(text)
        section = text[pos:end]
        if section.strip():
            sections.append(section)
    return sections

def _split_by_paragraphs(text):
    """Split text at double-newline paragraph boundaries."""
    parts = re.split(r'\n\s*\n', text)
    return [p for p in parts if p.strip()]

def _merge_small_chunks(chunks, max_chars):
    """Merge consecutive chunks that are below max_chars when combined."""
    merged = []
    current = ""
    for chunk in chunks:
        if current and len(current) + len(chunk) + 2 > max_chars:
            merged.append(current)
            current = chunk
        else:
            current = current + "\n\n" + chunk if current else chunk
    if current:
        merged.append(current)
    return merged

def _break_oversized(chunk, max_chars):
    """Break a single oversized chunk at paragraph or line boundaries."""
    if len(chunk) <= max_chars:
        return [chunk]
    # Try paragraph split first
    paragraphs = _split_by_paragraphs(chunk)
    if len(paragraphs) > 1:
        result = _merge_small_chunks(paragraphs, max_chars)
        # Recursively break any still-oversized pieces
        final = []
        for piece in result:
            if len(piece) > max_chars:
                final.extend(_break_oversized_by_lines(piece, max_chars))
            else:
                final.append(piece)
        return final
    return _break_oversized_by_lines(chunk, max_chars)

def _break_oversized_by_lines(text, max_chars):
    """Last resort: split at line boundaries."""
    chunks = []
    lines = text.split('\n')
    current_lines = []
    current_len = 0
    for line in lines:
        line_len = len(line) + 1
        if current_len + line_len > max_chars and current_lines:
            chunks.append('\n'.join(current_lines))
            current_lines = []
            current_len = 0
        current_lines.append(line)
        current_len += line_len
    if current_lines:
        chunks.append('\n'.join(current_lines))
    return chunks

def split_into_chunks(text, max_chars=10000):
    """Smart chunking: section headings → paragraphs → lines.

    Strategy:
    1. Detect structural markers (## headings, \\section{}, def/class)
    2. Split at those markers into semantic sections
    3. Merge small adjacent sections to fill up to max_chars
    4. Break any oversized section at paragraph then line boundaries
    """
    if len(text) <= max_chars:
        return [text]

    # Step 1: try structural split
    pattern = _detect_section_pattern(text)
    if pattern:
        sections = _split_by_pattern(text, pattern)
    else:
        # Fallback: split by paragraphs
        sections = _split_by_paragraphs(text)
        if len(sections) <= 1:
            # No paragraphs either, just lines
            return _break_oversized_by_lines(text, max_chars)

    # Step 2: merge small adjacent sections
    merged = _merge_small_chunks(sections, max_chars)

    # Step 3: break any oversized merged sections
    final = []
    for chunk in merged:
        if len(chunk) > max_chars:
            final.extend(_break_oversized(chunk, max_chars))
        else:
            final.append(chunk)

    return final

def extract_outline(text, max_outline_chars=1500):
    """Extract a structural outline: headings + first sentence of each paragraph.

    This gives the review model global context for each chunk, so it knows
    where the chunk sits in the overall document.
    """
    lines = text.split('\n')
    outline_parts = []
    in_paragraph = False

    for line in lines:
        stripped = line.strip()
        # Headings (Markdown, LaTeX, org-mode)
        if re.match(r'^#{1,4}\s+', stripped):
            outline_parts.append(stripped)
            in_paragraph = False
        elif re.match(r'^\\(?:section|subsection|chapter)\{', stripped):
            outline_parts.append(stripped)
            in_paragraph = False
        elif re.match(r'^\*{1,3}\s+', stripped):
            outline_parts.append(stripped)
            in_paragraph = False
        # First sentence of a new paragraph (after blank line)
        elif not stripped:
            in_paragraph = False
        elif not in_paragraph and len(stripped) > 10:
            # Take first sentence (up to first period/。or 80 chars)
            first_sent = re.split(r'[.。!！?？]\s', stripped)
            sentence = first_sent[0][:80]
            if sentence != stripped[:80]:
                sentence += "..."
            outline_parts.append(f"  - {sentence}")
            in_paragraph = True

    outline = '\n'.join(outline_parts)
    # Truncate if too long
    if len(outline) > max_outline_chars:
        outline = outline[:max_outline_chars] + "\n  ... (大纲已截断)"
    return outline

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Cross-model review via OpenRouter")
    parser.add_argument("--model", "-m", default=None,
                        help="Model alias (gpt/deepseek/gemini/glm/minimax/qwen/...) or full ID")
    parser.add_argument("--mode", default="general",
                        help=f"Review mode: {', '.join(REVIEW_PROMPTS.keys())}")
    parser.add_argument("--system", "-s", default=None,
                        help="Custom system prompt (overrides --mode)")
    parser.add_argument("--content", "-c", default=None,
                        help="Content to review")
    parser.add_argument("--file", "-f", default=None,
                        help="File to read content from")
    parser.add_argument("--stdin", action="store_true",
                        help="Read content from stdin")
    parser.add_argument("--list-models", action="store_true",
                        help="List model aliases")
    parser.add_argument("--list-modes", action="store_true",
                        help="List review modes")
    parser.add_argument("--check", action="store_true",
                        help="Check API key and connectivity")
    parser.add_argument("--chunk-size", type=int, default=0,
                        help="Max chars per chunk (0 = auto from model context window)")

    args = parser.parse_args()

    if args.list_models:
        print("Available model aliases:")
        seen = set()
        for alias, model_id in MODEL_ALIASES.items():
            if model_id not in seen:
                print(f"  /{alias:14s} -> {model_id}")
                seen.add(model_id)
            else:
                print(f"  /{alias:14s} -> {model_id}  (alias)")
        print(f"\nAPI Key: {'OK' if get_api_key() else 'NOT SET'}")
        print(f"Base URL: {get_base_url()}")
        return

    if args.list_modes:
        for name, prompt in REVIEW_PROMPTS.items():
            first_line = prompt.strip().split('\n')[0][:60]
            print(f"  {name:12s}  {first_line}...")
        return

    if args.check:
        key = get_api_key()
        base = get_base_url()
        print(f"API Key: {'OK (' + key[:12] + '...)' if key else 'NOT SET'}")
        print(f"Base URL: {base}")
        proxy = detect_proxy()
        print(f"Proxy: {proxy or 'none'}")
        if key:
            print("\nTesting connectivity...")
            try:
                result = call_api("openai/gpt-4o-mini", "Reply with exactly: OK", "test", proxy)
                print(f"Result: {result[:50]}")
                print("Connectivity: OK")
            except SystemExit:
                print("Connectivity: FAILED")
        return

    # Resolve model
    model_id = resolve_model(args.model)

    # Get content
    content = None
    if args.content:
        content = args.content
    elif args.file:
        with open(args.file, 'r', encoding='utf-8') as f:
            content = f.read()
    elif args.stdin:
        content = sys.stdin.read()
    else:
        print("错误: 请提供 --content、--file 或 --stdin", file=sys.stderr)
        sys.exit(1)

    if not content.strip():
        print("错误: 审阅内容为空", file=sys.stderr)
        sys.exit(1)

    # Resolve system prompt
    system_prompt = args.system or REVIEW_PROMPTS.get(args.mode, REVIEW_PROMPTS["general"])

    # Detect proxy
    proxy = detect_proxy()

    content_len = len(content)
    # chunk_size: user override > auto from model context > default
    if args.chunk_size > 0:
        chunk_size = args.chunk_size
    else:
        chunk_size = get_model_chunk_size(args.model)
    print(f"[Config] chunk_size={chunk_size:,} chars (model ctx-based)", file=sys.stderr)

    if content_len <= chunk_size:
        # Single-shot review
        print(f"[Review] {model_id} / mode={args.mode} / {content_len} chars", file=sys.stderr)
        result = call_api(model_id, system_prompt, content, proxy)
        print(result)
    else:
        # Chunked review: split → outline → review each with context → summarize
        chunks = split_into_chunks(content, chunk_size)
        total = len(chunks)
        print(f"[Review] {model_id} / mode={args.mode} / {content_len} chars -> {total} chunks", file=sys.stderr)

        # Extract global outline so each chunk reviewer knows the full structure
        outline = extract_outline(content)
        print(f"[Outline] {len(outline)} chars", file=sys.stderr)

        chunk_reviews = []
        for i, chunk in enumerate(chunks):
            chunk_prompt = (
                f"{system_prompt}\n\n"
                f"你正在审阅一篇完整文档的第 {i+1}/{total} 部分。\n"
                f"以下是整篇文档的结构大纲，帮你理解当前片段在全文中的位置：\n"
                f"---大纲开始---\n{outline}\n---大纲结束---\n\n"
                f"请审阅以下第 {i+1} 部分的内容，指出其中的问题。"
                f"如果发现需要参照其他部分才能判断的问题，请标注出来。"
            )
            print(f"[Chunk {i+1}/{total}] {len(chunk)} chars ...", file=sys.stderr)
            review = call_api(model_id, chunk_prompt, chunk, proxy)
            chunk_reviews.append(review)
            print(f"[Chunk {i+1}/{total}] done", file=sys.stderr)

        # Summarize all chunk reviews
        print(f"[Summary] merging {total} chunk reviews ...", file=sys.stderr)
        summary_prompt = (
            "你刚才分 {total} 次审阅了一篇完整文档的各个部分。"
            "以下是每个部分的审阅结果。请合并去重，输出一份完整的审阅意见：\n"
            "1. 去掉重复的问题\n"
            "2. 按严重程度排序（最严重的在前）\n"
            "3. 如果某个问题跨越多个部分，合并说明\n"
            "4. 最后给出总体评价和改进建议\n"
            "用中文回复。"
        ).format(total=total)

        all_reviews = "\n\n".join(
            f"=== 第 {i+1}/{total} 部分审阅 ===\n{r}"
            for i, r in enumerate(chunk_reviews)
        )
        result = call_api(model_id, summary_prompt, all_reviews, proxy)

        # Output: summary first, then individual chunk reviews as appendix
        print(result)
        print(f"\n{'='*60}")
        print(f"以上为 {total} 个分块审阅的合并结果。")
        print(f"总内容: {content_len} chars / 分块大小: {chunk_size} chars")


if __name__ == "__main__":
    main()
