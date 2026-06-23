"""
Utility module for Excel exporting.
Updates an Excel sheet incrementally with Tweet data and Sentiment analysis results.
"""
from __future__ import annotations

import openpyxl
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from pathlib import Path
from datetime import datetime
from typing import Any

def append_sentiment_to_excel(
    file_path: str | Path,
    tweet: dict[str, Any],
    sentiment: dict[str, Any]
) -> None:
    """
    Append a single tweet and its corresponding sentiment result to the target Excel file.
    Creates the file and styles headers if it does not exist.
    """
    file_path = Path(file_path)
    file_path.parent.mkdir(parents=True, exist_ok=True)

    headers = [
        "Tweet ID",
        "Tarih",
        "Yazar ID",
        "Tweet İçeriği",
        "Dil",
        "Duygu Durumu",
        "Duygu Skoru",
        "Ana Konu",
        "Özet Gerekçe"
    ]

    # Convert created_at date to a clean string format
    created_at_val = tweet.get("created_at")
    if isinstance(created_at_val, datetime):
        created_at_str = created_at_val.strftime("%Y-%m-%d %H:%M:%S")
    elif created_at_val:
        created_at_str = str(created_at_val)
    else:
        created_at_str = ""

    row_data = [
        tweet.get("tweet_id", ""),
        created_at_str,
        tweet.get("author_id", ""),
        tweet.get("text", ""),
        tweet.get("lang", ""),
        sentiment.get("sentiment", ""),
        sentiment.get("sentiment_score", 0.0),
        sentiment.get("key_topic", ""),
        sentiment.get("summary_reason", "")
    ]

    # Load existing workbook or create a new one
    if not file_path.exists():
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Sentiment Analizi"
        # Write headers
        ws.append(headers)

        # Style headers with a premium dark blue color scheme
        header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        header_fill = PatternFill(start_color="1F497D", end_color="1F497D", fill_type="solid")
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=col_idx)
            cell.font = header_font
            cell.fill = header_fill
    else:
        wb = openpyxl.load_workbook(file_path)
        ws = wb.active

    # Append the new record row
    ws.append(row_data)

    # Style data row cells slightly (optional, eg: left-aligned text, auto column auto-fit)
    for col in ws.columns:
        max_len = 0
        col_letter = get_column_letter(col[0].column)
        for cell in col:
            if cell.value is not None:
                max_len = max(max_len, len(str(cell.value)))
        # Restrict column width to avoid overly stretched columns for tweet body
        ws.column_dimensions[col_letter].width = min(max(max_len + 3, 10), 60)

    # Save to disk
    wb.save(file_path)
    wb.close()
