---
name: cross-review
description: |
  Cross-model review: send Claude's output to an external LLM for independent review via OpenRouter.
  Each model has its own slash command for quick access.

  Trigger on these commands:
  - "/cross-review" — review with default model (GPT)
  - "/cross-review setup" — configure API key
  - "/gpt" — review with GPT
  - "/deepseek" — review with DeepSeek
  - "/gemini" — review with Gemini
  - "/glm" — review with GLM (智谱)
  - "/minimax" — review with MiniMax
  - "/qwen" — review with Qwen (通义千问)
  - "/llama" — review with Llama
  - "/mistral" — review with Mistral

  Also trigger on phrases:
  - "让GPT审阅", "让别的模型看看", "交叉审阅", "cross review", "second opinion"
  - "用GPT检查", "让Gemini看看", "让DeepSeek审阅", "让GLM看看"

  Do NOT trigger on: "/review" (that's PR review), generic "review" without mentioning another model.
---

# Cross-Model Review Skill

Send Claude's output to a different AI model for independent review, catching blind spots that same-model self-review cannot find.

## Architecture

All API calls go through **OpenRouter** (`OPENAI_BASE_URL`), using one API key (`OPENAI_API_KEY`).
The script maps model aliases to OpenRouter model IDs.

Script: `C:\Users\ASUS\.claude\skills\gpt\scripts\review.py`
Config: `C:\Users\ASUS\.claude\skills\gpt\_config.json`

## Model Alias Table

| Slash Command | Alias | OpenRouter Model ID | Notes |
|---------------|-------|---------------------|-------|
| `/gpt` | gpt | openai/gpt-5.4 | GPT-5.4 (1M ctx) |
| `/deepseek` | deepseek | deepseek/deepseek-v3.2 | V3.2, math/code strong, cheap |
| `/gemini` | gemini | google/gemini-3.1-flash-lite-preview | ⚠️ China 403, needs proxy |
| `/glm` | glm | z-ai/glm-5.1 | 智谱 GLM-5.1 |
| `/minimax` | minimax | minimax/minimax-m2.7 | MiniMax M2.7 |
| `/qwen` | qwen | qwen/qwen3.6-plus | Qwen3.6 Plus (1M ctx) |
| `/llama` | llama | meta-llama/llama-4-maverick | Llama 4 Maverick (1M ctx) |
| `/mistral` | mistral | mistralai/mistral-large-2512 | Mistral Large |

Additional aliases: `gpt-pro`, `gpt-mini`, `gpt5`, `gpt4o`, `deepseek-r1`, `gemini-pro`, `glm-turbo`, `qwen-fast`.

## Review Modes

| Mode | Flag | Best For |
|------|------|----------|
| general | (default) | Logic, facts, bias detection |
| formula | `formula` | Math formulas, statistics, ML evaluation |
| experiment | `experiment` | Experiment design, controls, sample size |
| code | `code` | Bug detection, security, performance |
| paper | `paper` | Academic writing, reviewer perspective |

## Command Routing

Parse the ARGUMENTS to determine model and mode:

- `/gpt` → model=gpt, mode=auto-detect
- `/gpt formula` → model=gpt, mode=formula
- `/gpt code` → model=gpt, mode=code
- `/deepseek` → model=deepseek, mode=auto-detect
- `/deepseek formula` → model=deepseek, mode=formula
- `"setup"` or `"cross-review setup"` → run setup workflow
- `/gpt --save` → review + save result
- `/gpt --save formula` → review with formula mode + save

The **first word** of ARGUMENTS that matches a mode name becomes the mode.
The **model** is determined by which slash command was used (parsed from the skill invocation).

**IMPORTANT**: The skill name in the Skill tool is always "gpt", but the ARGUMENTS string
will contain the actual command typed by the user. Parse rules:

When the Skill tool is invoked, ARGUMENTS may look like:
- `""` (empty) → this is `/gpt` with no args → model=gpt
- `"formula"` → `/gpt formula` → model=gpt, mode=formula  
- `"setup"` → `/cross-review setup` → run setup
- `"--save formula"` → model=gpt, mode=formula, save=true

For other models, Claude should detect from the user's message which model they want:
- User types "/deepseek" → Claude calls Skill(gpt, args="deepseek")
- User types "/deepseek formula" → Claude calls Skill(gpt, args="deepseek formula")
- User types "/glm" → Claude calls Skill(gpt, args="glm")

So parse ARGUMENTS as: `[model_alias] [mode] [--save]`
- If first word is a known model alias → use that model
- If first word is a known mode → use default model (gpt), that mode
- If first word is "setup" → setup workflow

## Workflow: Review

1. **Parse arguments** to determine model and mode (see routing above)

2. **Identify content to review**:
   - Look at the conversation context for Claude's most recent substantial output
   - This could be: code, analysis, formula, experiment design, paper paragraph, etc.
   - Present a brief summary and ask user to confirm:
     ```
     准备发送以下内容进行审阅：
     ────────────────
     [前200字摘要]
     ────────────────
     长度: ~XXX 字 | 模型: GPT-4o | 模式: general
     
     确认发送？(可回复调整模式或模型)
     ```

3. **Write content to temp file**:
   ```bash
   # Write the content to review into a temp file to avoid shell escaping issues
   ```
   Use the Write tool to write content to `/tmp/gpt_review_input.txt`

4. **Call the review script**:
   ```bash
   python "C:\Users\ASUS\.claude\skills\gpt\scripts\review.py" \
     --model {model_alias} --mode {mode} --file /tmp/gpt_review_input.txt
   ```

5. **Present result**:
   ```
   ═══════════════════════════════════════
   跨模型审阅 — {model_name} ({model_id})
   ═══════════════════════════════════════
   
   {review result}
   
   ═══════════════════════════════════════
   ```
   Then say: "以上是 {model_name} 的审阅意见。你可以让我根据反馈修改，或忽略。"

6. **If --save**:
   - Create `.reviews/` in cwd if needed
   - Save to `.reviews/review_{YYYYMMDD_HHMMSS}_{model}.md`

## Workflow: Setup (`/cross-review setup`)

1. Check current config:
   ```bash
   python "C:\Users\ASUS\.claude\skills\gpt\scripts\review.py" --check
   ```

2. If API key is missing, guide user:
   - "请提供你的 OpenRouter API Key (从 https://openrouter.ai/keys 获取)"
   - User inputs key
   - Write to `_config.json`:
     ```json
     {
       "api_key": "sk-or-v1-xxx",
       "base_url": "https://openrouter.ai/api/v1"
     }
     ```
   - **IMPORTANT**: Do NOT store the API key in memory/MemoMind

3. Test connectivity:
   ```bash
   python "C:\Users\ASUS\.claude\skills\gpt\scripts\review.py" --check
   ```

4. Show available models:
   ```bash
   python "C:\Users\ASUS\.claude\skills\gpt\scripts\review.py" --list-models
   ```

## Auto-detect Review Mode

When user doesn't specify a mode, auto-detect from content:
- Contains `$`, `\frac`, `\sum`, `\int`, `\mathbb` → formula
- Contains `def `, `function `, `class `, `import `, triple backticks → code
- Contains 实验/experiment/control group/baseline/ablation → experiment
- Contains 论文/manuscript/abstract/introduction/methodology → paper
- Otherwise → general

## Large Content: Chunked Review (IMPORTANT)

**NEVER compress/truncate content for review. That defeats the purpose.**

The review script handles large content automatically:
- Content <= 10,000 chars → single API call
- Content > 10,000 chars → automatic chunked review:
  1. Split at paragraph boundaries (never mid-sentence)
  2. Each chunk reviewed independently ("this is part N/M")
  3. Final merge call: dedup, sort by severity, combine cross-chunk issues
  4. Total = N+1 API calls

**Claude's job for large files:**
1. Write the **FULL** content to `/tmp/gpt_review_input.txt` — do NOT truncate or extract
2. Call: `python review.py --model {model} --mode {mode} --file /tmp/gpt_review_input.txt`
3. The script handles everything. Present the merged result to user.
4. Use `--chunk-size 15000` to adjust chunk size if needed (default 10000)

## Error Handling

- **No API key**: Guide to `/cross-review setup`
- **Network error**: Show error, suggest checking proxy (`HTTPS_PROXY`)
- **403 on Gemini**: Note that Google models are blocked in China, suggest DeepSeek/GLM

## Notes

- Zero external Python dependencies (uses urllib)
- Proxy auto-detection: env vars → Windows registry
- All traffic goes through one OpenRouter endpoint
- API key stored in `_config.json` only, never in memory/MemoMind
- The review result goes into the conversation — Claude can then act on the feedback
