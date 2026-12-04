# 参考笔迹生成手写页面

一个面向Codex的技能：根据用户提供的原始笔迹样本，把PDF、文字或LaTeX材料生成手写页面图片，核对公式和表格，再按需打包A4 PDF、拼成A3及压缩。

图像由Codex环境的**内置图像工具**生成。Python脚本负责清单与PDF处理，不是图像模型客户端，不需要API密钥。笔迹是近似生成，不能保证逐字1:1复现。

## 安装和调用

把 `skills/generate-handwritten-pages` 文件夹复制到自己的Codex技能目录（通常为 `~/.codex/skills/`，如设置了 `CODEX_HOME` 则使用其 `skills/` 子目录）。

在Codex中提供自己的材料与笔迹原图，例如：

```text
使用 $generate-handwritten-pages。
按我提供的两张原始笔迹样本，把这份PDF生成至多5页A4手写图片。
正文照录，公式和编号不能改，不加页码。
另给PDF压缩版，保留未压缩母版与逐页图片。
```

需要保留附页、改变顺序或拼A3时直接说明。Skill会把内容来源与风格参考分开，不把样本中的身份、数字或题解复制进新材料。

## 辅助脚本

需要Python 3.10+。在独立虚拟环境中安装：

```bash
python -m pip install -r requirements.txt
```

- `build_prompts.py`：精确正文＋原始笔迹引用，生成逐页提示词计划。
- `package_pdf.py`：图片/PDF正文，A4或A3双页，追加指定原PDF页。
- `compress_pdf_images.py`：保持像素尺寸与页面结构，另存JPEG重编码的压缩版。

清单示例和命令见 [任务与打包格式](skills/generate-handwritten-pages/references/manifests.md)。脚本不自动调用图像生成。压缩是有损编码，不是无损处理；交付前仍要看最终PDF。

## 核心经验

- 每页直接引用原始手写样本，避免用AI生成图递推风格。
- 排印底图可能使字形变工整；精确文字/TeX与原笔迹图片通常值得先试。
- 公式要看根号范围、分母乘积、均值横线、正负号和条件句，不能只比最终数字。
- 局部编辑后复查整页，并确认选用清单已切换到修订图。
- 原始照片/预习附页直接保留，PDF拼页和压缩使用确定性工具。

## 上传GitHub

本目录可作为仓库根目录，或把 `skills/generate-handwritten-pages/` 合入已有技能仓库。可直接上传整个目录的文件；不需要上传运行时生成的材料。

包内没有个人姓名、学号、原始笔迹样本、报告扫描件、绝对本机路径或API密钥。`inputs/`、`runs/`、`local/`和环境文件已在忽略规则中；真实材料建议放在这些本地目录。

依赖与验证说明见 [验证记录](VALIDATION.md)。
