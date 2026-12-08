"""1Hz Thermal Data Logger for 6S2P Battery Pack (CMA Top View):
1) HIKMICRO QF310 6-zone max temperatures (ISAPI)
2) HIKMICRO QF310 radiometric JPEG (+ optional raw .bin)
"""
import csv
from datetime import datetime
import json
import math
from pathlib import Path
import re
import time
import xml.etree.ElementTree as ET

import requests
from requests.auth import HTTPDigestAuth

# ==========================================
# 사용자 설정 영역
# ==========================================
PROJECT_DIR = Path(r"C:\Users\CENOTech\PycharmProjects\PythonProject29")
LOG_DIR = PROJECT_DIR / "logs"

# 1) 공통 주기 설정
POLL_INTERVAL = 1.0           # 전체 기록 주기 (초)

# 2) HIKMICRO 열화상 카메라 설정
CAM_HOST = "192.168.0.200"
CAM_USER = "admin"
CAM_PASS = "ceno#2026"
CAM_CHANNEL = 1
CAM_SESSION_ID = 1
NUM_ZONES = 6                 # 6S2P CMA 상단 측정 구역 수 (ID 1 ~ 6)

SAVE_IMAGES = True            # 방사측정 JPEG 저장 여부
SAVE_RADIOMETRIC_BIN = False  # 픽셀별 원본 온도 바이너리(.bin) 저장 여부
IMAGE_EVERY_N_SEC = 1         # 이미지 저장 간격 (1이면 매 초)
# ==========================================

TEMP_URLS = [
    f"http://{CAM_HOST}/ISAPI/Thermal/channels/{CAM_CHANNEL}/thermometry/{CAM_SESSION_ID}/rulesTemperatureInfo?format=json",
    f"http://{CAM_HOST}/ISAPI/Thermal/channels/{CAM_CHANNEL}/thermometry/{CAM_SESSION_ID}/rulesTemperatureInfo",
]

RADIOMETRIC_URLS = [
    f"http://{CAM_HOST}/ISAPI/Thermal/channels/{CAM_CHANNEL}/thermometry/jpegPicWithAppendData?format=json",
    f"http://{CAM_HOST}/ISAPI/Thermal/channels/{CAM_CHANNEL}/thermometry/jpegPicWithAppendData",
    f"http://{CAM_HOST}/ISAPI/Thermal/channels/{CAM_CHANNEL}/thermometry/{CAM_SESSION_ID}/jpegPicWithAppendData?format=json",
]


def extract_from_json(obj) -> dict[int, float]:
    found = {}

    def walk(item):
        if isinstance(item, dict):
            if "id" in item and "maxTemperature" in item:
                try:
                    index = int(item["id"])
                    value = float(item["maxTemperature"])
                    if 1 <= index <= NUM_ZONES and math.isfinite(value):
                        found[index] = value
                except (ValueError, TypeError):
                    pass
            for value in item.values():
                walk(value)
        elif isinstance(item, list):
            for value in item:
                walk(value)

    walk(obj)
    return found


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def extract_from_xml(payload: bytes) -> dict[int, float]:
    root = ET.fromstring(payload)
    found = {}
    for elem in root.iter():
        if local_name(elem.tag) != "ThermometryRulesTemperatureInfo":
            continue
        values = {local_name(child.tag): child.text for child in elem}
        if "id" not in values or "maxTemperature" not in values:
            continue
        try:
            index = int(values["id"])
            value = float(values["maxTemperature"])
            if 1 <= index <= NUM_ZONES and math.isfinite(value):
                found[index] = value
        except (TypeError, ValueError):
            pass
    return found


def fetch_thermal_zones(session: requests.Session, auth: HTTPDigestAuth) -> dict[int, float]:
    failures = []
    for url in TEMP_URLS:
        try:
            res = session.get(
                url,
                auth=auth,
                timeout=2.5,
                headers={"Accept": "application/json, application/xml"},
                allow_redirects=False,
            )
            if res.status_code != 200:
                failures.append(f"HTTP {res.status_code}")
                continue
            body = res.content.lstrip()
            if body.startswith((b"{", b"[")):
                data = extract_from_json(res.json())
            elif body.startswith(b"<") or body.startswith(b"\xef\xbb\xbf<"):
                data = extract_from_xml(res.content)
            else:
                failures.append("알 수 없는 응답 형식")
                continue
            if data:
                return data
            failures.append("데이터 없음")
        except (requests.RequestException, json.JSONDecodeError, ET.ParseError) as exc:
            failures.append(str(exc))
    raise RuntimeError("; ".join(failures))


def parse_radiometric_response(res: requests.Response):
    content = res.content
    ctype = res.headers.get("Content-Type", "")

    if content.startswith(b"\xff\xd8"):
        eoi = content.find(b"\xff\xd9")
        if eoi != -1:
            return content[: eoi + 2], content[eoi + 2 :]
        return content, b""

    boundary_match = re.search(r"boundary=([^\s;]+)", ctype, re.IGNORECASE)
    if boundary_match:
        boundary = boundary_match.group(1).strip('"').encode("ascii", errors="ignore")
        parts = content.split(b"--" + boundary)
        jpeg_bytes = None
        append_bytes = b""
        for part in parts:
            if b"\r\n\r\n" not in part:
                continue
            header_raw, body = part.split(b"\r\n\r\n", 1)
            body = body.rstrip(b"\r\n")
            if body.endswith(b"--"):
                body = body[:-2].rstrip(b"\r\n")
            if body.startswith(b"\xff\xd8") or b"image/jpeg" in header_raw.lower():
                jpeg_bytes = body
            elif b"application/octet-stream" in header_raw.lower():
                append_bytes = body
        if jpeg_bytes:
            return jpeg_bytes, append_bytes

    soi = content.find(b"\xff\xd8")
    eoi = content.rfind(b"\xff\xd9")
    if soi != -1 and eoi != -1 and eoi > soi:
        return content[soi : eoi + 2], content[eoi + 2 :]

    return None, b""


def detect_radiometric_url(session: requests.Session, auth: HTTPDigestAuth) -> str | None:
    for url in RADIOMETRIC_URLS:
        try:
            res = session.get(url, auth=auth, timeout=3.0, allow_redirects=False)
            if res.status_code == 200:
                jpeg_bytes, _ = parse_radiometric_response(res)
                if jpeg_bytes and jpeg_bytes.startswith(b"\xff\xd8"):
                    return url
        except requests.RequestException:
            continue
    return None


def fetch_radiometric(session: requests.Session, auth: HTTPDigestAuth, rad_url: str):
    res = session.get(rad_url, auth=auth, timeout=3.0, allow_redirects=False)
    if res.status_code != 200:
        raise RuntimeError(f"HTTP {res.status_code}")
    jpeg_bytes, append_bytes = parse_radiometric_response(res)
    if not jpeg_bytes:
        raise RuntimeError("JPEG 파싱 실패")
    return jpeg_bytes, append_bytes


def poll_camera_bundle(
    session: requests.Session,
    auth: HTTPDigestAuth,
    rad_url: str | None,
    save_img_now: bool,
    image_dir: Path,
    file_ts: str,
) -> dict:
    """열화상 6개 구역 최고온도 + 방사측정 이미지를 함께 수집"""
    result = {"zones": {}, "image_file": "", "error": None}
    try:
        result["zones"] = fetch_thermal_zones(session, auth)
    except RuntimeError as e:
        result["error"] = f"온도오류({e})"

    if rad_url and save_img_now:
        try:
            jpeg_bytes, append_bytes = fetch_radiometric(session, auth, rad_url)
            img_name = f"radiometric_{file_ts}.jpg"
            (image_dir / img_name).write_bytes(jpeg_bytes)
            if SAVE_RADIOMETRIC_BIN and append_bytes:
                (image_dir / f"radiometric_{file_ts}.bin").write_bytes(append_bytes)
            result["image_file"] = img_name
        except RuntimeError as e:
            err_msg = f"이미지오류({e})"
            result["error"] = f"{result['error']}, {err_msg}" if result["error"] else err_msg

    return result


def main():
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    session_ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_path = LOG_DIR / f"thermal_6S2P_log_{session_ts}.csv"
    image_dir = LOG_DIR / f"radiometric_{session_ts}"

    # 1) 열화상 카메라 사전 연결 확인
    auth = HTTPDigestAuth(CAM_USER, CAM_PASS)
    cam_session = requests.Session()
    try:
        first_zones = fetch_thermal_zones(cam_session, auth)
        print(f"[카메라] 온도 API 연결 성공 ({len(first_zones)}/{NUM_ZONES}개 구역 감지)")
    except RuntimeError as e:
        print(f"[카메라 경고] 온도 API 초기 연결 실패: {e}")

    rad_url = None
    if SAVE_IMAGES:
        rad_url = detect_radiometric_url(cam_session, auth)
        if rad_url:
            image_dir.mkdir(parents=True, exist_ok=True)
            print(f"[카메라] 방사측정 이미지 API 연결 성공 -> {image_dir}")
        else:
            print("[카메라 경고] 방사측정 이미지 엔드포인트 미감지 (이미지 저장 생략)")

    # CSV 헤더: Timestamp + Image_File + 열화상 6구역(6열)
    headers = ["Timestamp", "Image_File"] + [f"IR_ID{i:02d}_max_C" for i in range(1, NUM_ZONES + 1)]

    print(f"\nCSV 저장 경로: {csv_path}")
    print("1초 주기 열화상 기록 시작... (중지: PyCharm 정지 버튼 ■ 또는 Ctrl+C)\n")

    step = 0
    try:
        with open(csv_path, mode="w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(headers)

            while True:
                loop_start = time.monotonic()
                now_dt = datetime.now()
                now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
                file_ts = now_dt.strftime("%Y%m%d_%H%M%S")
                save_img_now = bool(rad_url and (step % IMAGE_EVERY_N_SEC == 0))

                cam_data = poll_camera_bundle(
                    cam_session, auth, rad_url, save_img_now, image_dir, file_ts
                )

                zones = cam_data["zones"]
                ir_cols = [zones.get(i, "") for i in range(1, NUM_ZONES + 1)]

                row = [now_str, cam_data["image_file"]] + ir_cols
                writer.writerow(row)
                f.flush()

                # 콘솔 출력
                if zones:
                    max_ir_id = max(zones, key=zones.get)
                    zone_summary = " ".join([f"Z{i}:{zones[i]:.1f}" for i in sorted(zones)])
                    ir_msg = f"IR({len(zones)}/{NUM_ZONES}) Peak=ID{max_ir_id:02d}({zones[max_ir_id]}°C) [{zone_summary}]"
                else:
                    ir_msg = f"IR=미수신({cam_data['error']})"

                img_msg = f"| IMG={cam_data['image_file']}" if cam_data["image_file"] else ""
                print(f"[{now_str}] {ir_msg} {img_msg}".strip())

                step += 1
                elapsed = time.monotonic() - loop_start
                if elapsed < POLL_INTERVAL:
                    time.sleep(POLL_INTERVAL - elapsed)

    except KeyboardInterrupt:
        print(f"\n기록이 종료되었습니다.\n- CSV 파일: {csv_path}")
        if rad_url:
            print(f"- 방사측정 이미지 폴더: {image_dir}")
    finally:
        cam_session.close()


if __name__ == "__main__":
    main()