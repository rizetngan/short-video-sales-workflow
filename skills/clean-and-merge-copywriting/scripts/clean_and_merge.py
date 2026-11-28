import os
import re
import argparse
import json
from pathlib import Path
import docx
from docx.shared import Pt, Inches
from docx.enum.text import WD_ALIGN_PARAGRAPH

DEFAULT_RULES = {
    "leading_noise": ["[music]", "[音乐]", "[instrumental]"],
    "replacements": {},
    "product_categories": [],
    "default_category": "商品文案",
}


def load_rules(path=None):
    rules = dict(DEFAULT_RULES)
    if path is not None:
        custom = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if not isinstance(custom, dict) or set(custom) - set(DEFAULT_RULES):
            raise ValueError("Invalid copy-rules.json keys")
        rules.update(custom)
    noise = rules["leading_noise"]
    replacements = rules["replacements"]
    categories = rules["product_categories"]
    if not isinstance(noise, list) or any(not isinstance(x, str) or not x.strip() for x in noise):
        raise ValueError("leading_noise must be a list of nonempty strings")
    if not isinstance(replacements, dict) or any(not isinstance(k, str) or not k.strip() or not isinstance(v, str) for k, v in replacements.items()):
        raise ValueError("replacements must map nonempty strings to strings")
    if not isinstance(rules["default_category"], str) or not rules["default_category"].strip():
        raise ValueError("default_category must be nonempty")
    if not isinstance(categories, list):
        raise ValueError("product_categories must be a list")
    for item in categories:
        if (not isinstance(item, dict) or set(item) != {"name", "keywords"}
                or not isinstance(item["name"], str) or not item["name"].strip()
                or not isinstance(item["keywords"], list) or not item["keywords"]
                or any(not isinstance(k, str) or not k.strip() for k in item["keywords"])):
            raise ValueError("Invalid product category")
    return rules


def normalize_noise(text):
    return re.sub(r"[\s，。！？、,.?!]+", "", text).casefold()


def is_bgm_line(line, rules):
    return not line.strip() or normalize_noise(line) in {
        normalize_noise(value) for value in rules["leading_noise"]
    }


def clean_and_correct_text(text, rules=None):
    rules = load_rules() if rules is None else rules
    cleaned = []
    started = False
    for line in text.splitlines():
        line = line.strip()
        if not started and is_bgm_line(line, rules):
            continue
        started = True
        # Remove ASR-inserted spaces between Chinese characters or digits;
        # preserve ordinary English word boundaries.
        line = re.sub(r"(?<=[\u4e00-\u9fff])[ \t]+(?=[\u4e00-\u9fff])", "", line)
        line = re.sub(r"(?<=\d)[ \t]+(?=\d)", "", line)
        cleaned.append(line)
    content = "\n".join(cleaned)
    # Match literal project-provided phrases once, longest first.
    replacements = rules["replacements"]
    if replacements:
        pattern = re.compile("|".join(re.escape(k) for k in sorted(replacements, key=lambda k: (-len(k), k))))
        content = pattern.sub(lambda m: replacements[m.group(0)], content)
    return content.strip()


def get_product_name(filename, rules=None):
    rules = load_rules() if rules is None else rules
    matches = [item["name"] for item in rules["product_categories"]
               if any(k.casefold() in filename.casefold() for k in item["keywords"])]
    if len(set(matches)) > 1:
        raise ValueError(f"Ambiguous category for {filename}")
    return matches[0] if matches else rules["default_category"]


def process_copywriting(input_dir, output_docx, rules_path=None):
    rules = load_rules(rules_path)
    files = [f for f in os.listdir(input_dir) if os.path.isfile(os.path.join(input_dir, f)) and f.endswith('.txt')]
    
    data = []
    
    print(f"Processing {len(files)} files in: {input_dir}")
    for f in sorted(files):
        path = os.path.join(input_dir, f)
        
        # Read file
        try:
            with open(path, 'r', encoding='utf-8') as file:
                content = file.read()
        except:
            with open(path, 'r', encoding='gbk') as file:
                content = file.read()
                
        print(f"File: {f}")
        cleaned_content = clean_and_correct_text(content, rules)
        
        # Save back to file
        try:
            with open(path, 'w', encoding='utf-8') as file:
                file.write(cleaned_content + "\n")
        except Exception as e:
            print(f"  Error writing text file: {e}")
            
        product = get_product_name(f, rules)
        if cleaned_content:
            data.append({
                'filename': f,
                'product': product,
                'content': cleaned_content
            })
        else:
            print(f"  [Warning] Excluded empty file after cleanup: {f}")
            try:
                os.remove(path)
                print(f"  [Deleted] Empty file: {f}")
            except Exception as e:
                print(f"  [Delete Error] {e}")

    # Group by product
    grouped = {}
    for item in data:
        prod = item['product']
        if prod not in grouped:
            grouped[prod] = []
        grouped[prod].append(item)
        
    # Generate Word Document
    doc = docx.Document()
    
    # Page margins
    for section in doc.sections:
        section.top_margin = Inches(1)
        section.bottom_margin = Inches(1)
        section.left_margin = Inches(1)
        section.right_margin = Inches(1)
        
    # Title
    title = doc.add_paragraph()
    title_run = title.add_run("商品短视频文案汇编")
    title_run.font.name = '微软雅黑'
    title_run.font.size = Pt(22)
    title_run.bold = True
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    
    subtitle = doc.add_paragraph()
    subtitle_run = subtitle.add_run("合并与清洗版 • 基于语义进行纠错与去噪")
    subtitle_run.font.name = '微软雅黑'
    subtitle_run.font.size = Pt(12)
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    
    doc.add_paragraph().paragraph_format.space_after = Pt(20)
    
    product_order = sorted(grouped)
    
    available_products = [prod for prod in product_order if prod in grouped]
    section_numbers = ["一", "二", "三", "四", "五", "六"]

    for section_index, prod in enumerate(available_products, 1):
        if prod not in grouped:
            continue
            
        # Section Heading
        h1 = doc.add_paragraph()
        number = section_numbers[section_index - 1] if section_index <= len(section_numbers) else str(section_index)
        h1_run = h1.add_run(f"{number}、 {prod}")
        h1_run.font.name = '微软雅黑'
        h1_run.font.size = Pt(16)
        h1_run.bold = True
        h1.paragraph_format.space_before = Pt(20)
        h1.paragraph_format.space_after = Pt(10)
        
        # Add files
        for i, item in enumerate(grouped[prod], 1):
            h2 = doc.add_paragraph()
            h2_run = h2.add_run(f"（{i}）{os.path.splitext(item['filename'])[0]}")
            h2_run.font.name = '微软雅黑'
            h2_run.font.size = Pt(12)
            h2_run.bold = True
            h2.paragraph_format.space_before = Pt(12)
            h2.paragraph_format.space_after = Pt(6)
            
            content_para = doc.add_paragraph()
            content_run = content_para.add_run(item['content'])
            content_run.font.name = '宋体'
            content_run.font.size = Pt(10.5)
            content_para.paragraph_format.space_after = Pt(8)
            content_para.paragraph_format.line_spacing = 1.15
            
    doc.save(output_docx)
    print(f"\nDocument successfully saved to: {output_docx}")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Clean and merge transcribed copywriting files.")
    parser.add_argument("--input", required=True, help="Input directory containing text files")
    parser.add_argument("--output", required=True, help="Output DOCX file path")
    parser.add_argument("--rules", type=Path, help="Optional project-local JSON rules")
    args = parser.parse_args()
    
    process_copywriting(args.input, args.output, args.rules)
