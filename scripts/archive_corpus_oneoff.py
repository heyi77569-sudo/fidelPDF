"""一次性归档脚本：把桌面 pdf翻译/pdf文件 下的 PDF 按内容重命名并归档到 corpus/。

复制 -> 校验 md5 -> 删除源文件，并生成 corpus/rename_manifest.json 记录映射关系。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

SRC = Path("/Users/heyi/Desktop/pdf翻译/pdf文件")
REPO = Path("/Users/heyi/personal-project/fidelPDF")
CORPUS = REPO / "corpus"

# (源文件名, 目标子目录, 新文件名, 语言, 是否扫描件, 内容说明)
PLAN: list[tuple[str, str, str, str, bool, str]] = [
    # ---------- 01_tables_reports ----------
    ("0d241e44dd0a40adabcd37f26889901b.pdf", "01_tables_reports",
     "shandong_city_service_college_transcript_zh.pdf", "zh", False,
     "山东城市服务职业学院学生学业成绩单（合并单元格课程表）"),
    ("212e328e852f4e359c9a23ffb5b0d667.pdf", "01_tables_reports",
     "sgs_sds_cr_target_en_2026.pdf", "en", False,
     "SGS 安全数据表 SDS（Cr Target / 新晟材料），多段左右对照表格"),
    ("ff07497b501949ff9a2448846c1d006a.pdf", "01_tables_reports",
     "jike_inspection_report_green_tea_JK260119113G_zh.pdf", "zh", False,
     "吉克检测 绿茶检验报告 JK260119113G（检验项目表 + 结论）"),
    ("Google.org 2025 Impact Report.pdf", "01_tables_reports",
     "google_org_impact_report_2025_en.pdf", "en", False,
     "Google.org 2025 影响力报告（数据图表 + 目录）"),
    ("ai_index_report_2026.pdf", "01_tables_reports",
     "stanford_ai_index_report_2026_en.pdf", "en", False,
     "斯坦福 AI Index Report 2026（425 页，大量图表）"),
    # ---------- 02_academic_twocol ----------
    ("0cc1c9c37b234040aa63c48048f0feb8.pdf", "02_academic_twocol",
     "organoids_gynecologic_cancer_chemoresistance_scientometrics_en.pdf", "en", False,
     "妇科肿瘤类器官耐药性文献计量学论文（上标/脚注/图表）"),
    ("1.pdf", "02_academic_twocol",
     "bone_metastases_checkpoint_blockade_osteopontin_en.pdf", "en", False,
     "Cell 系骨转移与免疫检查点治疗论文（双栏 + 图形摘要）"),
    ("2c0aea458c744cae96a9a0a33a81dae6.pdf", "02_academic_twocol",
     "auxetic_poisson_ratio_cementitious_composites_en.pdf", "en", False,
     "Elsevier 负泊松比增强水泥基复合材料（双栏 + 公式）"),
    ("344d2b06590d47b983406716a8c6499c.pdf", "02_academic_twocol",
     "electroacupuncture_patellar_scar_bone_arthrosurgery_en.pdf", "en", False,
     "Bone and Arthrosurgery Science 电针治疗髌骨瘢痕论文"),
    ("39ce018f86a6407389dc313e1fb7923f.pdf", "02_academic_twocol",
     "oxazine_macrocycle_single_molecule_photophysics_en.pdf", "en", False,
     "Angewandte Chemie 氧杂菁-大环主客体单分子光物理（上标/脚注密）"),
    ("74f40ac1159a473089f1e6f184a1db30.pdf", "02_academic_twocol",
     "pb2_adsorption_semi_ipn_hydrogel_frontiers_chem_en.pdf", "en", False,
     "Frontiers in Chemistry 半互穿网络水凝胶除铅（双栏 + 反应式）"),
    ("b5cedd53fd7a45d092ea9b47298feaf2.pdf", "02_academic_twocol",
     "alkaline_effluent_graphite_recovery_fenton_en.pdf", "en", False,
     "J. Water Process Eng. 碱性废液 Fenton 氧化 + 硫酸钠回收（双栏）"),
    ("bd280a4d9e204aa690b3d7ad27548773.pdf", "02_academic_twocol",
     "comsol_mixed_mode_debonding_laminated_composite_en.pdf", "en", False,
     "COMSOL 层合复合材料混合模式脱粘模型文档（公式 + 单栏）"),
    ("bitcoin.pdf", "02_academic_twocol",
     "bitcoin_peer_to_peer_electronic_cash_en.pdf", "en", False,
     "比特币白皮书（双栏 + 公式）"),
    ("f5beff978de0401fb5fdaec6933adf2c.pdf", "02_academic_twocol",
     "beginners_guide_cyclic_voltammetry_jchemeduc_en.pdf", "en", False,
     "J. Chem. Educ. 循环伏安法入门（ACS 双栏 + 化学式上下标）"),
    ("raft.pdf", "02_academic_twocol",
     "raft_understandable_consensus_algorithm_extended_en.pdf", "en", False,
     "Raft 共识算法论文扩展版（双栏 + 伪代码）"),
    ("s41467-026-77130-x_reference.pdf", "02_academic_twocol",
     "ai_self_driving_microscope_leukemia_detection_en.pdf", "en", False,
     "Nature Communications 低成本白血病检测自驱显微镜（双栏）"),
    # ---------- 03_brochure_manual ----------
    ("10cc1190ce1240a9b40b4f03200fba67.pdf", "03_brochure_manual",
     "cwdz71cy_temperature_transmitter_catalog_en.pdf", "en", False,
     "CWDZ71CY 防腐蚀分体防爆温度变送器产品画册"),
    ("CWDZ71C产品资料英文.pdf", "03_brochure_manual",
     "cwdz71cy_temperature_transmitter_catalog_en_dup.pdf", "en", False,
     "同上（md5 完全相同的重复件）"),
    ("1a4cba04d0104f4cb795db4dbabbc546.pdf", "03_brochure_manual",
     "powder_metallurgy_oil_bearing_catalog_cn_en.pdf", "zh+en", False,
     "陕西崇明贸易 粉末冶金含油轴承中英画册（A3 横版）"),
    ("31f6efebfa3a475faf092c741f504181.pdf", "03_brochure_manual",
     "apc_mge_rack_enclosure_engineering_drawing_A3_en.pdf", "en", False,
     "APC-MGE/Schneider 机柜钣金工程图（A3，图框 + 尺寸标注）"),
    ("88da58b36b5f417c8ce25355737e69d8.pdf", "03_brochure_manual",
     "leased_housing_tents_vinyl_cover_drawing_A3_en.pdf", "en", False,
     "租赁式帐篷膜结构 CAD 图纸（A3，尺寸线密集）"),
    ("b408fddf940c49b0aaa4c420657cb71e.pdf", "03_brochure_manual",
     "educational_guide_vol3_iss4_2026_en.pdf", "en", False,
     "Educational Guide Vol.3 Iss.4 2026（InDesign A3 横版图文）"),
    ("ebbf73bb3d394dae9aca353843cc388d.pdf", "03_brochure_manual",
     "wmu_guest_online_application_guide_en.pdf", "en", False,
     "西密歇根大学访学在线申请分步指南（PPT 截图 + 步骤说明）"),
    ("f4f2c5b1e41b46528445c78a8a783a24.pdf", "03_brochure_manual",
     "mim_equipment_tianyue_catalog_en.pdf", "en", False,
     "深圳鼎正荣华 MIM 注射成型产线设备画册（CorelDRAW 转曲 A3）"),
    ("nanlite_forza150_fiche.pdf", "03_brochure_manual",
     "nanlite_forza_150_spec_sheet_en.pdf", "en", False,
     "Nanlite Forza 150 灯具技术参数页（CorelDRAW 文字转曲、无文本层）"),
    ("SpiritIsland_RulesReference_v1.2 (1).pdf", "03_brochure_manual",
     "spirit_island_rules_reference_v1_2_en.pdf", "en", False,
     "Spirit Island 规则速查表（多栏 + 图标混排）"),
    # ---------- 04_scanned_seal ----------
    ("c0f93b01844c4fcda23ea93d8aad0cd7.pdf", "04_scanned_seal",
     "sanrio_hello_kitty_design_sheet_ja_scan_67p.pdf", "ja", True,
     "三丽鸥 Hello Kitty 设定/设计稿（整页扫描图，82ppi，无文本层，67 页）"),
    ("121.pdf", "04_scanned_seal",
     "sanrio_hello_kitty_design_sheet_ja_scan_19p_excerpt.pdf", "ja", True,
     "同上扫描件的第 1-19 页摘录（逐页像素一致，重复子集）"),
    ("26916b6ae18542bea1ca39689a7a7dbf.pdf", "04_scanned_seal",
     "irish_employment_permit_chen_2026_scan_en.pdf", "en", True,
     "爱尔兰企业、旅游与就业部就业许可批准函 + 许可页（扫描件、含签章）"),
    # ---------- 05_multilang_misc ----------
    ("Everdell_Reglas_Spanish (1).pdf", "05_multilang_misc",
     "everdell_rulebook_es.pdf", "es", False,
     "Everdell 桌游西班牙语规则书（多语种样例）"),
    ("output_de_dual_side.pdf", "05_multilang_misc",
     "sgs_sds_cr_target_en_de_dual_side.pdf", "en+de", False,
     "SGS 安全数据表英文/德文左右对照版（双语并排表格）"),
]


def md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def page_count(path: Path) -> int | None:
    try:
        out = subprocess.run(["pdfinfo", str(path)], capture_output=True, text=True, timeout=120).stdout
    except Exception:
        return None
    for line in out.splitlines():
        if line.startswith("Pages:"):
            try:
                return int(line.split(":", 1)[1].strip())
            except ValueError:
                return None
    return None


def main() -> int:
    records = []
    errors = []
    for src_name, subdir, new_name, lang, scanned, note in PLAN:
        src = SRC / src_name
        if not src.exists():
            errors.append(f"missing source: {src}")
            continue
        dst_dir = CORPUS / subdir
        dst_dir.mkdir(parents=True, exist_ok=True)
        dst = dst_dir / new_name
        if dst.exists():
            errors.append(f"target exists, skipped: {dst}")
            continue
        digest = md5(src)
        shutil.copy2(src, dst)
        if md5(dst) != digest:
            errors.append(f"md5 mismatch after copy: {dst}")
            continue
        pages = page_count(dst)
        records.append(
            {
                "subdir": subdir,
                "new_name": new_name,
                "rel_path": f"{subdir}/{new_name}",
                "original_name": src_name,
                "language": lang,
                "scanned": scanned,
                "pages": pages,
                "bytes": dst.stat().st_size,
                "md5": digest,
                "note": note,
            }
        )
        src.unlink()

    manifest_path = CORPUS / "rename_manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "generated_at": "2026-12-14",
                "source_dir": str(SRC),
                "count": len(records),
                "items": sorted(records, key=lambda r: r["rel_path"]),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"archived={len(records)} errors={len(errors)}")
    for e in errors:
        print("ERROR", e)
    left = sorted(p.name for p in SRC.glob("*.pdf"))
    print("remaining in source dir:", left)
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
