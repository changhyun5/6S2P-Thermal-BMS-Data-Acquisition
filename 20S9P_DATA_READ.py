import csv
import time
from datetime import datetime
from pathlib import Path
import serial
import serial.tools.list_ports

# ==========================================
# 사용자 설정 영역
# ==========================================
PROJECT_DIR = Path(r"C:\Users\CENOTech\PycharmProjects\PythonProject29")
LOG_DIR = PROJECT_DIR / "logs"

COM_PORT = "COM3"          # 장치 관리자 또는 실행 시 출력되는 포트 번호로 변경
BAUD_RATE = 9600           # DALY BMS 표준 UART 통신 속도
POLL_INTERVAL = 1.0        # 기록 주기 (초)
NUM_CELLS = 20             # 직렬 셀 수 (20S)
# ==========================================


def list_available_ports():
    """현재 PC에 연결된 COM 포트 목록 출력"""
    ports = list(serial.tools.list_ports.comports())
    if not ports:
        print("[알림] 현재 감지된 COM 포트가 없습니다. USB-UART 케이블 연결을 확인하세요.")
    else:
        print("=== 감지된 COM 포트 목록 ===")
        for p in ports:
            print(f" - {p.device}: {p.description}")
        print("============================\n")


def build_daly_request(cmd_id: int) -> bytes:
    """DALY 표준 UART 13바이트 요청 프레임 생성"""
    frame = bytearray([
        0xA5,  # Start Flag
        0x40,  # Host Address (PC -> BMS)
        cmd_id,
        0x08,  # Data Length (8 bytes)
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00
    ])
    checksum = sum(frame) & 0xFF
    frame.append(checksum)
    return bytes(frame)


def read_frame(ser: serial.Serial, expected_cmd: int, timeout: float = 0.5) -> bytes | None:
    """응답 13바이트 프레임 수신 및 체크섬 검증"""
    deadline = time.time() + timeout
    buf = bytearray()
    while time.time() < deadline:
        if ser.in_waiting:
            buf.extend(ser.read(ser.in_waiting))
            while len(buf) >= 13:
                if buf[0] == 0xA5 and buf[1] == 0x01 and buf[2] == expected_cmd:
                    packet = bytes(buf[:13])
                    if (sum(packet[:12]) & 0xFF) == packet[12]:
                        return packet
                    del buf[0]
                else:
                    del buf[0]
        time.sleep(0.01)
    return None


def query_pack_summary(ser: serial.Serial) -> dict:
    """0x90: 총전압(V), 전류(A), SOC(%) 조회"""
    ser.reset_input_buffer()
    ser.write(build_daly_request(0x90))
    pkt = read_frame(ser, 0x90)
    if not pkt:
        return {}
    total_v = int.from_bytes(pkt[4:6], "big") * 0.1
    raw_curr = int.from_bytes(pkt[8:10], "big")
    current_a = round((raw_curr - 30000) * 0.1, 2)
    soc = round(int.from_bytes(pkt[10:12], "big") * 0.1, 1)
    return {"total_v": round(total_v, 2), "current_a": current_a, "soc": soc}


def query_temperatures(ser: serial.Serial) -> list[int]:
    """0x92: NTC 온도 센서 값(°C) 조회"""
    ser.reset_input_buffer()
    ser.write(build_daly_request(0x92))
    pkt = read_frame(ser, 0x92)
    if not pkt:
        return []
    max_t = pkt[4] - 40
    min_t = pkt[6] - 40
    return [max_t, min_t]


def query_cell_voltages(ser: serial.Serial, num_cells: int = 20) -> list[float]:
    """0x95: 개별 셀 전압(V) 조회"""
    ser.reset_input_buffer()
    ser.write(build_daly_request(0x95))
    frames_needed = (num_cells + 2) // 3
    cells = [0.0] * num_cells
    deadline = time.time() + 1.0
    buf = bytearray()
    received_frames = 0

    while time.time() < deadline and received_frames < frames_needed:
        if ser.in_waiting:
            buf.extend(ser.read(ser.in_waiting))
            while len(buf) >= 13:
                if buf[0] == 0xA5 and buf[1] == 0x01 and buf[2] == 0x95:
                    pkt = bytes(buf[:13])
                    del buf[:13]
                    if (sum(pkt[:12]) & 0xFF) == pkt[12]:
                        frame_no = pkt[4]
                        if frame_no == 0xFF:
                            break
                        for i in range(3):
                            cell_idx = (frame_no - 1) * 3 + i
                            if cell_idx < num_cells:
                                mv = int.from_bytes(pkt[5 + i * 2 : 7 + i * 2], "big")
                                cells[cell_idx] = round(mv / 1000.0, 4)
                        received_frames += 1
                else:
                    del buf[0]
        time.sleep(0.01)
    return cells


def main():
    list_available_ports()

    # 저장 폴더 생성: C:\Users\CENOTech\PycharmProjects\PythonProject29\logs
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_path = LOG_DIR / f"daly_20S_log_{timestamp_str}.csv"

    headers = (
        ["Timestamp", "Total_V", "Current_A", "SOC_%", "Max_V", "Min_V", "Diff_mV", "Max_T_C", "Min_T_C"]
        + [f"Cell_{i:02d}_V" for i in range(1, NUM_CELLS + 1)]
    )

    print(f"[{COM_PORT}] DALY BMS 연결 시도 중... (중지: 빨간색 정지 버튼 또는 Ctrl+C)")
    try:
        ser = serial.Serial(COM_PORT, BAUD_RATE, timeout=0.5)
    except serial.SerialException as e:
        print(f"\n[오류] {COM_PORT} 포트를 열 수 없습니다: {e}")
        print("-> 1) 위 목록에서 실제 연결된 COM 포트 번호로 COM_PORT 값을 수정했는지 확인하세요.")
        print("-> 2) BMS Tool / BmsMonitor 프로그램에서 COM 포트 연결이 해제되었는지 확인하세요.")
        return

    with ser, open(csv_path, mode="w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        print(f"CSV 저장 경로: {csv_path}\n")

        try:
            while True:
                loop_start = time.time()
                now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

                summary = query_pack_summary(ser)
                temps = query_temperatures(ser)
                cells = query_cell_voltages(ser, NUM_CELLS)

                if summary and any(v > 0 for v in cells):
                    valid_cells = [v for v in cells if v > 0]
                    max_v = max(valid_cells)
                    min_v = min(valid_cells)
                    diff_mv = round((max_v - min_v) * 1000, 1)
                    max_t = temps[0] if len(temps) >= 1 else ""
                    min_t = temps[1] if len(temps) >= 2 else ""

                    row = [
                        now,
                        summary["total_v"],
                        summary["current_a"],
                        summary["soc"],
                        max_v,
                        min_v,
                        diff_mv,
                        max_t,
                        min_t,
                    ] + cells

                    writer.writerow(row)
                    f.flush()

                    max_idx = cells.index(max_v) + 1
                    min_idx = cells.index(min_v) + 1
                    print(
                        f"[{now}] V={summary['total_v']:5.2f}V | I={summary['current_a']:6.2f}A | "
                        f"SOC={summary['soc']:5.1f}% | Max=C{max_idx:02d}({max_v:.3f}V) | "
                        f"Min=C{min_idx:02d}({min_v:.3f}V) | Diff={diff_mv:5.1f}mV | T={max_t}°C"
                    )
                else:
                    print(f"[{now}] BMS 응답 대기 중...")

                elapsed = time.time() - loop_start
                if elapsed < POLL_INTERVAL:
                    time.sleep(POLL_INTERVAL - elapsed)

        except KeyboardInterrupt:
            print(f"\n기록 종료. 파일이 저장되었습니다:\n{csv_path}")


if __name__ == "__main__":
    main()