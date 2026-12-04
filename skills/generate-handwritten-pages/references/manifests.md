# 任务与打包清单

## 提示词任务

将下面结构保存为自己的 `job.json`。清单中的文件路径相对该JSON所在目录；这些是输入格式示例，需要提供实际材料，不是仓库附带的样本。

```json
{
  "max_pages": 2,
  "style_references": ["inputs/reference-1.png", "inputs/reference-2.png"],
  "style_notes": "根据实际样本填写偏旁、连笔、数字和公式的特征。",
  "paper_notes": "白色无横线A4纸，黑色签字笔。",
  "page_numbers": false,
  "pages": [
    {"content_file": "content/page-01.tex", "checks": ["根号只罩住3，负号与ω₀²保持。"]},
    {"content_file": "content/page-02.txt", "checks": ["分母包含两个括号的完整乘积。"]}
  ]
}
```

`max_pages`控制生成页数，必须为正整数；它不自动计入后续附页或A3物理页数。使用相应限制时另行核对总量。`style_notes`应来自当前原稿观察，示例文字本身不是风格。不要把姓名、学号或日期从样本带入此字段。

运行：

```bash
python skills/generate-handwritten-pages/scripts/build_prompts.py \
  --job runs/task/job.json --output runs/task/prompts.json
```

输出每页的 `prompt`、`referenced_image_paths`、`transparent_background`，供内置图像工具调用。辅助页号/正文路径不属于工具参数。

## PDF打包

图片正文，A4输出：

```json
{
  "output": "deliverables/homework.pdf",
  "layout": "A4",
  "title": "作业",
  "body": {"images": ["generated/page-01.png", "generated/page-02.png"]},
  "appendices": []
}
```

已有PDF正文选择第1至9页，正文两张A4拼一张A3，后接原PDF第6页预习和两页原始数据：

```json
{
  "output": "deliverables/report.pdf",
  "layout": "A3-2up",
  "title": "实验报告",
  "body": {"pdf": "body-with-data.pdf", "pages": [1,2,3,4,5,6,7,8,9]},
  "appendices": [
    {"pdf": "original.pdf", "pages": [6], "label": "预习报告"},
    {"pdf": "body-with-data.pdf", "pages": [10,11], "label": "原始数据"}
  ]
}
```

所有打包路径同样相对清单，PDF页码从1开始。`body`二选一：`images`，或`pdf`与可选`pages`；省略`pages`表示全部页。`appendices`按列表顺序拼接，省略其`pages`也表示全部页。

```bash
python skills/generate-handwritten-pages/scripts/package_pdf.py \
  --manifest runs/task/package.json
```

`A3-2up`只拼正文，按1+2、3+4顺序左右并排；奇数页右半留白。附页直接保留原PDF尺寸。需要预习也并入A3时，应把它明确纳入正文清单，不暗中改变范围。辅助书签/元数据不在纸面增加标题或页码。
