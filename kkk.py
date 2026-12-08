
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from pathlib import Path

# ==================================================
# 1. 기본 설정
# ==================================================
file_path = Path(
    r"C:\Users\CENOTech\PycharmProjects\PythonProject29\data\charge_Data_4_260408.log"
)

save_dir = file_path.parent

TARGET_CURRENT = 5.0
TARGET_CAPACITY = 10.4

SERIES = 6
PARALLEL = 2

np.random.seed(42)

# ==================================================
# 2. 원본 데이터 불러오기
# ==================================================
df = pd.read_csv(file_path, skiprows=2)
df.columns = df.columns.str.strip()

df["TimeStamp"] = pd.to_datetime(df["TimeStamp"])

df = df.sort_values("TimeStamp")
df = df.drop_duplicates("TimeStamp")
df = df.reset_index(drop=True)

time_sec = (
    df["TimeStamp"] - df["TimeStamp"].iloc[0]
).dt.total_seconds().to_numpy()

# mV -> V
v1 = df["Cell 1 Voltage"].to_numpy() / 1000
v2 = df["Cell 2 Voltage"].to_numpy() / 1000
v3 = df["Cell 3 Voltage"].to_numpy() / 1000
v4 = df["Cell 16 Voltage"].to_numpy() / 1000

# mA -> A
original_current = df["CC2 Current"].to_numpy() / 1000
original_current = np.maximum(original_current, 0)

# ==================================================
# 3. 충전량 계산 함수
# ==================================================
def calculate_capacity(current, time):
    dt = np.diff(time)

    average_current = (
        current[:-1] + current[1:]
    ) / 2

    capacity_step = average_current * dt / 3600

    return np.insert(np.cumsum(capacity_step), 0, 0)


original_capacity = calculate_capacity(
    original_current, time_sec
)[-1]

# ==================================================
# 4. 6S2P 셀 전압 데이터 생성
# ==================================================
mean_voltage = (v1 + v2 + v3 + v4) / 4


def smooth_noise(size, amplitude):
    noise = np.random.normal(0, amplitude, size)

    return (
        pd.Series(noise)
        .rolling(window=25, center=True, min_periods=1)
        .mean()
        .to_numpy()
    )


# Cell 5 합성
v5 = (
    0.6 * v2
    + 0.4 * mean_voltage
    + 0.003
    + smooth_noise(len(df), 0.002)
)

# Cell 6 합성
v6 = (
    0.6 * v4
    + 0.4 * mean_voltage
    - 0.003
    + smooth_noise(len(df), 0.002)
)

cell_voltages = np.column_stack(
    [v1, v2, v3, v4, v5, v6]
)

cell_voltages = np.round(cell_voltages, 3)

# 6개 직렬 그룹 전압 합산
pack_voltage = np.sum(cell_voltages, axis=1)

# ==================================================
# 5. 최대 충전 전류 5A 설정
# ==================================================
original_peak = np.max(original_current)

if original_peak <= 0:
    raise ValueError("충전 전류 데이터가 없습니다.")

charge_current = (
    original_current / original_peak
) * TARGET_CURRENT

charge_current = np.clip(
    charge_current, 0, TARGET_CURRENT
)

initial_capacity = calculate_capacity(
    charge_current, time_sec
)[-1]

# ==================================================
# 6. 목표 충전량 10.4Ah 시뮬레이션
# ==================================================
if initial_capacity <= 0:
    raise ValueError("충전량을 계산할 수 없습니다.")

time_scale = TARGET_CAPACITY / initial_capacity

simulation_time_sec = time_sec * time_scale

# Series 형태로 생성하여 인덱스 오류 방지
new_timestamp = pd.Series(
    df["TimeStamp"].iloc[0]
    + pd.to_timedelta(simulation_time_sec, unit="s")
)

cumulative_capacity = calculate_capacity(
    charge_current,
    simulation_time_sec
)

final_capacity = cumulative_capacity[-1]

total_hours = simulation_time_sec[-1] / 3600

# ==================================================
# 7. CSV 파일 저장
# ==================================================
result = pd.DataFrame({
    "TimeStamp": new_timestamp,

    "Cell 1 Voltage (V)": cell_voltages[:, 0],
    "Cell 2 Voltage (V)": cell_voltages[:, 1],
    "Cell 3 Voltage (V)": cell_voltages[:, 2],
    "Cell 4 Voltage (V)": cell_voltages[:, 3],
    "Cell 5 Voltage (V)": cell_voltages[:, 4],
    "Cell 6 Voltage (V)": cell_voltages[:, 5],

    "Stack Voltage (V)": pack_voltage,
    "Charge Current (A)": charge_current,
    "Cumulative Capacity (Ah)": cumulative_capacity,
    "Data Type": "Simulation"
})

csv_path = save_dir / "charge_Data_6S2P_simulated.csv"

result.to_csv(
    csv_path,
    index=False,
    encoding="utf-8-sig"
)

# ==================================================
# 8. 셀 6개 전압 및 충전 전류 그래프
# ==================================================
fig, ax1 = plt.subplots(figsize=(15, 7))

colors = [
    "red",
    "orange",
    "green",
    "purple",
    "brown",
    "magenta"
]

for i in range(6):
    ax1.plot(
        new_timestamp,
        cell_voltages[:, i],
        color=colors[i],
        linewidth=1.3,
        label=f"Cell {i + 1} Voltage"
    )

ax1.set_xlabel("Time (HH:MM)")

ax1.set_ylabel(
    "Cell Voltage (V)",
    color="red",
    fontweight="bold"
)

ax1.tick_params(axis="y", labelcolor="red")
ax1.set_ylim(3.0, 4.25)
ax1.grid(True, linestyle="--", alpha=0.4)

ax2 = ax1.twinx()

ax2.plot(
    new_timestamp,
    charge_current,
    color="tab:blue",
    linewidth=1.5,
    label="Charge Current"
)

ax2.set_ylabel(
    "Current (A)",
    color="tab:blue",
    fontweight="bold"
)

ax2.tick_params(axis="y", labelcolor="tab:blue")
ax2.set_ylim(-0.2, 5.2)
ax2.set_yticks(np.arange(0, 5.1, 1))

ax1.xaxis.set_major_formatter(
    mdates.DateFormatter("%H:%M")
)

lines1, labels1 = ax1.get_legend_handles_labels()
lines2, labels2 = ax2.get_legend_handles_labels()

ax1.legend(
    lines1 + lines2,
    labels1 + labels2,
    loc="upper left"
)

plt.title(
    "6S2P Battery Charging Curve (CC-CV) - Simulation",
    fontsize=16,
    fontweight="bold"
)

plt.tight_layout()

plt.savefig(
    save_dir / "6S2P_Charging_Curve.png",
    dpi=300,
    bbox_inches="tight"
)

# ==================================================
# 9. 전체 배터리 팩 전압 및 전류 그래프
# ==================================================
fig, ax1 = plt.subplots(figsize=(15, 7))

ax1.plot(
    new_timestamp,
    pack_voltage,
    color="red",
    linewidth=2,
    label="Pack Voltage"
)

ax1.set_xlabel("Time (HH:MM)")

ax1.set_ylabel(
    "Pack Voltage (V)",
    color="red",
    fontweight="bold"
)

ax1.tick_params(axis="y", labelcolor="red")
ax1.grid(True, linestyle="--", alpha=0.4)

ax2 = ax1.twinx()

ax2.plot(
    new_timestamp,
    charge_current,
    color="tab:blue",
    linewidth=1.5,
    label="Charge Current"
)

ax2.set_ylabel(
    "Current (A)",
    color="tab:blue",
    fontweight="bold"
)

ax2.tick_params(axis="y", labelcolor="tab:blue")
ax2.set_ylim(-0.2, 5.2)
ax2.set_yticks(np.arange(0, 5.1, 1))

ax1.xaxis.set_major_formatter(
    mdates.DateFormatter("%H:%M")
)

lines1, labels1 = ax1.get_legend_handles_labels()
lines2, labels2 = ax2.get_legend_handles_labels()

ax1.legend(
    lines1 + lines2,
    labels1 + labels2,
    loc="upper left"
)

plt.title(
    "6S2P Battery Pack Voltage and Current - Simulation",
    fontsize=16,
    fontweight="bold"
)

plt.tight_layout()

plt.savefig(
    save_dir / "6S2P_Pack_Voltage.png",
    dpi=300,
    bbox_inches="tight"
)

# ==================================================
# 10. 누적 충전량 그래프
# ==================================================
plt.figure(figsize=(12, 5))

plt.plot(
    new_timestamp,
    cumulative_capacity,
    color="green",
    linewidth=2,
    label="Cumulative Capacity"
)

plt.axhline(
    TARGET_CAPACITY,
    color="red",
    linestyle="--",
    label="Target: 10.4 Ah"
)

# 마지막 시간값
last_timestamp = new_timestamp.iloc[-1]

plt.scatter(
    last_timestamp,
    final_capacity,
    color="red",
    zorder=5
)

plt.annotate(
    f"{final_capacity:.2f} Ah",
    xy=(last_timestamp, final_capacity),
    xytext=(-80, -25),
    textcoords="offset points",
    fontsize=12,
    fontweight="bold"
)

plt.gca().xaxis.set_major_formatter(
    mdates.DateFormatter("%H:%M")
)

plt.xlabel("Time (HH:MM)")
plt.ylabel("Capacity (Ah)")

plt.title(
    "6S2P Battery Charging Capacity - Simulation",
    fontsize=15,
    fontweight="bold"
)

plt.grid(True, linestyle="--", alpha=0.4)
plt.legend()
plt.tight_layout()

plt.savefig(
    save_dir / "6S2P_Charging_Capacity.png",
    dpi=300,
    bbox_inches="tight"
)

# ==================================================
# 11. 최종 결과 출력
# ==================================================
print("=" * 60)
print("6S2P BATTERY CHARGING RESULT (SIMULATION)")
print("=" * 60)

print(f"Battery Configuration : {SERIES}S{PARALLEL}P")
print(f"Total Physical Cells  : {SERIES * PARALLEL}")
print(f"Voltage Channels      : {SERIES}")
print(f"Data Samples          : {len(result):,}")

print("-" * 60)

print(f"Original Capacity     : {original_capacity:.3f} Ah")
print(f"Maximum Current       : {np.max(charge_current):.3f} A")
print(f"Maximum Pack Voltage  : {np.max(pack_voltage):.3f} V")
print(f"Final Pack Voltage    : {pack_voltage[-1]:.3f} V")
print(f"Time Scaling Factor   : {time_scale:.4f}")
print(f"Total Charging Time   : {total_hours:.3f} hours")
print(f"Total Charging Time   : {total_hours * 60:.2f} min")

print("-" * 60)

for i in range(6):
    print(
        f"Final Cell {i + 1} Voltage  : "
        f"{cell_voltages[-1, i]:.3f} V"
    )

print("-" * 60)

print(f"Target Capacity       : {TARGET_CAPACITY:.3f} Ah")
print(f"Final Charge Capacity : {final_capacity:.3f} Ah")

print("=" * 60)
print(f"Save Directory: {save_dir}")
print("=" * 60)

plt.show()
0