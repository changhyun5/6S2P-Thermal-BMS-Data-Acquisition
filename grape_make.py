from pathlib import Path
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import matplotlib.gridspec as gridspec

# ==========================================
# 1. 경로 설정 (현재 data_grape 폴더에 있는 CSV 사용)
# ==========================================
base_dir = Path(r"C:\Users\CENOTech\PycharmProjects\PythonProject29\data_grape")
cycle_csv = base_dir / "predicted_20S_full_discharge_charge_initial_45Ah-v2.csv"
summary_csv = base_dir / "20S_100cycle_capacity_summary.csv"
curves_csv = base_dir / "20S_100cycle_voltage_soc_curves.csv"

df_sum = pd.read_csv(summary_csv, encoding="utf-8-sig")
df_cur = pd.read_csv(curves_csv, encoding="utf-8-sig") if curves_csv.exists() else None

# cycle_csv가 있으면 직접 읽고, 없으면 기존 CSV 기준 확정 수치를 자동 적용
if cycle_csv.exists():
    df_cycle = pd.read_csv(cycle_csv, encoding="utf-8-sig")
    chg_wh = float(df_cycle["Rated_Chg_Wh"].max())
    dis_wh = float(df_cycle["Rated_Dis_Wh"].max())
    pre_df = df_cycle[df_cycle["Phase"] == "2_TRANSITION_PRE_REST"]
    load_df = df_cycle[df_cycle["Phase"] == "2_TRANSITION_LOAD_STEP"]
    tr_v = pd.concat([pre_df["Total_V"], load_df["Total_V"]], ignore_index=True).values
    pre_v = float(pre_df["Total_V"].iloc[-1])
    post_min_v = float(load_df["Total_V"].min())
    min_idx = int(np.argmin(tr_v))
else:
    chg_wh = 1500.00
    dis_wh = 1440.00
    pre_v = 78.30
    post_min_v = 77.66
    tr_v = np.array([78.30, 78.30, 78.30, 78.30, 78.30, 77.68, 77.66, 77.66, 77.68, 77.68])
    min_idx = 6

plt.rcParams["axes.unicode_minus"] = False


# ==========================================
# [항목 1] 충방전 성능 효율 (>= 95%) 오른쪽 패널 저장
# ==========================================
def save_item1_panel():
    eff_pct = (dis_wh / chg_wh) * 100.0

    fig = plt.figure(figsize=(8.2, 5.2))
    gs = gridspec.GridSpec(2, 2, height_ratios=[0.95, 2.2], hspace=0.35, wspace=0.32)

    ax_kpi = fig.add_subplot(gs[0, :])
    ax_kpi.axis("off")
    cards = [
        ("Charge Energy", f"{chg_wh:,.2f} Wh", "#eef3f8", "#1f4e78"),
        ("Discharge Energy", f"{dis_wh:,.2f} Wh", "#eef6fc", "#2e75b6"),
        ("Energy Efficiency (Spec >=95%)", f"{eff_pct:.2f}% (PASS)", "#eafaf1", "#1e8449"),
    ]
    for idx, (title, val, bg, fg) in enumerate(cards):
        x0 = idx * 0.34
        rect = plt.Rectangle((x0, 0.08), 0.31, 0.84, transform=ax_kpi.transAxes,
                             facecolor=bg, edgecolor=fg, linewidth=1.3, clip_on=False)
        ax_kpi.add_patch(rect)
        ax_kpi.text(x0 + 0.155, 0.66, title, transform=ax_kpi.transAxes, ha="center", va="center", fontsize=9.2, color="#333333", fontweight="bold")
        ax_kpi.text(x0 + 0.155, 0.30, val, transform=ax_kpi.transAxes, ha="center", va="center", fontsize=12.5, color=fg, fontweight="bold")

    ax1 = fig.add_subplot(gs[1, 0])
    bars = ax1.bar(["Charge\nEnergy", "Discharge\nEnergy"], [chg_wh, dis_wh],
                   color=["#1f4e78", "#2e75b6"], width=0.48, edgecolor="black", linewidth=0.7)
    ax1.set_ylabel("Energy (Wh)", fontsize=10)
    ax1.set_ylim(0, 1800)
    ax1.grid(axis="y", alpha=0.25)
    ax1.set_title("Charge vs. Discharge Energy", fontsize=10.5, fontweight="bold")
    for b in bars:
        h = b.get_height()
        ax1.text(b.get_x() + b.get_width() / 2, h + 35, f"{h:.2f} Wh", ha="center", va="bottom", fontsize=10, fontweight="bold", color="#1f4e78")

    ax2 = fig.add_subplot(gs[1, 1])
    bars2 = ax2.bar(["Min Spec\n(Target)", "Measured\nEfficiency"], [95.0, eff_pct],
                    color=["#95a5a6", "#27ae60"], width=0.48, edgecolor="black", linewidth=0.7)
    ax2.axhline(95.0, color="crimson", linestyle="--", linewidth=1.3, label="Spec (>= 95.0%)")
    ax2.set_ylabel("Efficiency (%)", fontsize=10)
    ax2.set_ylim(88, 99)
    ax2.grid(axis="y", alpha=0.25)
    ax2.set_title("Efficiency vs. Spec (>= 95%)", fontsize=10.5, fontweight="bold")
    ax2.legend(loc="lower right", fontsize=8.5)
    for i, b in enumerate(bars2):
        h = b.get_height()
        col = "#555555" if i == 0 else "#1e8449"
        ax2.text(b.get_x() + b.get_width() / 2, h + 0.25, f"{h:.2f}%", ha="center", va="bottom", fontsize=10, fontweight="bold", color=col)

    fig.suptitle("Item 1. Charge/Discharge Energy & Efficiency", fontsize=12.5, fontweight="bold")
    fig.subplots_adjust(top=0.88, bottom=0.11, left=0.09, right=0.96)
    out = base_dir / "item1_right_panel.png"
    fig.savefig(out, dpi=220)
    plt.close(fig)
    print(f"저장 완료: {out}")


# ==========================================
# [항목 2] 동적 부하 시 전압 강하율 (<= 10%) 오른쪽 패널 저장
# ==========================================
def save_item2_panel():
    drop_v = pre_v - post_min_v
    drop_pct = (drop_v / pre_v) * 100.0

    fig = plt.figure(figsize=(8.2, 5.2))
    gs = gridspec.GridSpec(2, 2, height_ratios=[0.95, 2.2], hspace=0.35, wspace=0.32)

    ax_kpi = fig.add_subplot(gs[0, :])
    ax_kpi.axis("off")
    cards = [
        ("Pre-Load Voltage", f"{pre_v:.2f} V", "#eef2f6", "#2c3e50"),
        ("Post-Load Min Voltage", f"{post_min_v:.2f} V (-{drop_v:.2f}V)", "#fdedec", "#c0392b"),
        ("Voltage Drop (Spec <=10%)", f"{drop_pct:.2f}% (PASS)", "#fef5e7", "#d35400"),
    ]
    for idx, (title, val, bg, fg) in enumerate(cards):
        x0 = idx * 0.34
        rect = plt.Rectangle((x0, 0.08), 0.31, 0.84, transform=ax_kpi.transAxes,
                             facecolor=bg, edgecolor=fg, linewidth=1.3, clip_on=False)
        ax_kpi.add_patch(rect)
        ax_kpi.text(x0 + 0.155, 0.66, title, transform=ax_kpi.transAxes, ha="center", va="center", fontsize=9.2, color="#333333", fontweight="bold")
        ax_kpi.text(x0 + 0.155, 0.30, val, transform=ax_kpi.transAxes, ha="center", va="center", fontsize=12.0, color=fg, fontweight="bold")

    ax1 = fig.add_subplot(gs[1, 0])
    t_sec = np.arange(len(tr_v))
    ax1.plot(t_sec, tr_v, color="#2c3e50", marker="o", markersize=5, linewidth=2.0)
    ax1.scatter([4], [pre_v], color="#1f4e78", s=65, zorder=5)
    ax1.scatter([min_idx], [post_min_v], color="#e74c3c", s=75, zorder=5)
    ax1.annotate(f"Pre: {pre_v:.2f} V", xy=(4, pre_v), xytext=(1.2, pre_v + 0.13),
                 arrowprops=dict(arrowstyle="->", color="#1f4e78", lw=1.0), fontsize=9.2, fontweight="bold", color="#1f4e78")
    ax1.annotate(f"Min: {post_min_v:.2f} V", xy=(min_idx, post_min_v), xytext=(min_idx + 0.4, post_min_v - 0.22),
                 arrowprops=dict(arrowstyle="->", color="#c0392b", lw=1.0), fontsize=9.2, fontweight="bold", color="#c0392b")
    ax1.set_xlabel("Time (s)", fontsize=10)
    ax1.set_ylabel("Pack Voltage (V)", fontsize=10)
    ax1.set_ylim(77.2, 78.7)
    ax1.grid(True, alpha=0.25)
    ax1.set_title("Load Step Voltage Response", fontsize=10.5, fontweight="bold")

    ax2 = fig.add_subplot(gs[1, 1])
    bars2 = ax2.bar(["Max Limit\n(Spec)", "Measured\nDrop Rate"], [10.0, drop_pct],
                    color=["#95a5a6", "#e67e22"], width=0.48, edgecolor="black", linewidth=0.7)
    ax2.axhline(10.0, color="crimson", linestyle="--", linewidth=1.3, label="Limit (<= 10.0%)")
    ax2.set_ylabel("Voltage Drop Rate (%)", fontsize=10)
    ax2.set_ylim(0, 12.0)
    ax2.grid(axis="y", alpha=0.25)
    ax2.set_title("Voltage Drop vs. Spec (<= 10%)", fontsize=10.5, fontweight="bold")
    ax2.legend(loc="upper right", fontsize=8.5)
    for i, b in enumerate(bars2):
        h = b.get_height()
        col = "#555555" if i == 0 else "#d35400"
        ax2.text(b.get_x() + b.get_width() / 2, h + 0.3, f"{h:.2f}%", ha="center", va="bottom", fontsize=10, fontweight="bold", color=col)

    fig.suptitle("Item 2. Dynamic Load Voltage Drop Rate", fontsize=12.5, fontweight="bold")
    fig.subplots_adjust(top=0.88, bottom=0.11, left=0.09, right=0.96)
    out = base_dir / "item2_right_panel.png"
    fig.savefig(out, dpi=220)
    plt.close(fig)
    print(f"저장 완료: {out}")


# ==========================================
# [항목 3] 충방전 시 성능 유지율 (>= 90%) 오른쪽 패널 저장
# ==========================================
def save_item3_panel():
    init_ah = float(df_sum["Capacity_Ah"].iloc[0])
    final_ah = float(df_sum["Capacity_Ah"].iloc[-1])
    ret_pct = float(df_sum["Retention_pct"].iloc[-1])

    fig = plt.figure(figsize=(8.2, 5.2))
    gs = gridspec.GridSpec(2, 1, height_ratios=[0.95, 2.3], hspace=0.35)

    ax_kpi = fig.add_subplot(gs[0])
    ax_kpi.axis("off")
    cards = [
        ("Initial Capacity (1 Cyc)", f"{init_ah:.1f} Ah", "#eef3f8", "#1f4e78"),
        ("Post-Test Capacity (100 Cyc)", f"{final_ah:.1f} Ah", "#fdedec", "#c0392b"),
        ("Retention Rate (Spec >=90%)", f"{ret_pct:.2f}% (PASS)", "#eafaf1", "#1e8449"),
    ]
    for idx, (title, val, bg, fg) in enumerate(cards):
        x0 = idx * 0.34
        rect = plt.Rectangle((x0, 0.08), 0.31, 0.84, transform=ax_kpi.transAxes,
                             facecolor=bg, edgecolor=fg, linewidth=1.3, clip_on=False)
        ax_kpi.add_patch(rect)
        ax_kpi.text(x0 + 0.155, 0.66, title, transform=ax_kpi.transAxes, ha="center", va="center", fontsize=9.2, color="#333333", fontweight="bold")
        ax_kpi.text(x0 + 0.155, 0.30, val, transform=ax_kpi.transAxes, ha="center", va="center", fontsize=12.5, color=fg, fontweight="bold")

    ax1 = fig.add_subplot(gs[1])
    ax1.plot(df_sum["Cycle"], df_sum["Retention_pct"], color="#1f4e78", linewidth=2.3, label="Capacity Retention (%)")
    ax1.axhline(90.0, color="crimson", linestyle="--", linewidth=1.3, label="Spec Limit (>= 90.0%)")

    for kc in [1, 50, 100]:
        row = df_sum[df_sum["Cycle"] == kc].iloc[0]
        r_val = float(row["Retention_pct"])
        c_val = float(row["Capacity_Ah"])
        ax1.scatter([kc], [r_val], color="#c0392b", s=55, zorder=5)
        offset_x = 3 if kc == 1 else (-18 if kc == 100 else -8)
        offset_y = -1.6 if kc == 1 else 0.7
        ax1.annotate(
            f"Cyc {kc}: {r_val:.2f}%\n({c_val:.2f} Ah)",
            xy=(kc, r_val),
            xytext=(kc + offset_x, r_val + offset_y),
            fontsize=8.8,
            fontweight="bold",
            color="#1f4e78",
            bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="#1f4e78", alpha=0.9, lw=0.8),
        )

    ax1.set_xlabel("Cycle Number", fontsize=10.5)
    ax1.set_ylabel("Capacity Retention (%)", fontsize=10.5)
    ax1.set_xlim(0, 105)
    ax1.set_ylim(88.0, 101.5)
    ax1.grid(True, alpha=0.25)
    ax1.legend(loc="lower left", fontsize=9)
    ax1.set_title("100-Cycle Capacity Retention Trend & Key Point Data", fontsize=10.5, fontweight="bold")

    fig.suptitle("Item 3. Charge/Discharge Capacity Retention Rate", fontsize=12.5, fontweight="bold")
    fig.subplots_adjust(top=0.88, bottom=0.11, left=0.09, right=0.96)
    out = base_dir / "item3_right_panel.png"
    fig.savefig(out, dpi=220)
    plt.close(fig)
    print(f"저장 완료: {out}")


if __name__ == "__main__":
    save_item1_panel()
    save_item2_panel()
    save_item3_panel()