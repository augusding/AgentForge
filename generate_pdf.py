#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib import colors
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
import os

# 注册中文字体
try:
    # 尝试注册中文字体
    pdfmetrics.registerFont(TTFont('SimHei', 'C:/Windows/Fonts/simhei.ttf'))
    font_name = 'SimHei'
except:
    # 如果找不到SimHei，使用默认字体
    font_name = 'Helvetica'

# 数据
data = [
    ["序号No.", "产品名称Product Name", "数量Qty.", "备注Remark", "产品图片Product Image"],
    ["1", "FLABAR T10000", "48000", "Disposable.\nStock in CN warehouse.\n12 flavors.", ""],
    ["2", "FLABAR Flow-Pod", "100000", "Detachable.\nStock in CN warehouse.\n16 flavor.", ""],
    ["3", "FLABAR Flow-Battery", "50000", "Detachable.\nStock in CN warehouse.\n3 colors.", ""],
    ["4", "AMMO Onyx", "40000", "Disposable.\nStock in CN warehouse.\n12 flavors.", ""]
]

# 创建PDF文档
output_path = "菲律宾库存20251117.pdf"
doc = SimpleDocTemplate(output_path, pagesize=A4)

# 创建样式
styles = getSampleStyleSheet()
title_style = ParagraphStyle(
    'CustomTitle',
    parent=styles['Heading1'],
    fontName=font_name,
    fontSize=16,
    spaceAfter=30
)

# 创建内容
content = []

# 添加标题
title = Paragraph("菲律宾库存清单 - 2025年11月17日", title_style)
content.append(title)
content.append(Spacer(1, 20))

# 创建表格
table = Table(data, colWidths=[60, 150, 60, 150, 80])

# 设置表格样式
table_style = TableStyle([
    ('BACKGROUND', (0, 0), (-1, 0), colors.grey),
    ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
    ('FONTNAME', (0, 0), (-1, -1), font_name),
    ('FONTSIZE', (0, 0), (-1, 0), 12),
    ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
    ('BACKGROUND', (0, 1), (-1, -1), colors.beige),
    ('GRID', (0, 0), (-1, -1), 1, colors.black),
    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
])

table.setStyle(table_style)
content.append(table)

# 生成PDF
doc.build(content)

print(f"PDF文件已生成: {output_path}")
print(f"文件大小: {os.path.getsize(output_path)} bytes")