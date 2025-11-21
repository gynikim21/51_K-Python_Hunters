# 도서관 좌석 선점 방지 시스템
# 열람실 선택 + 예약 제거 + 퇴실=사용 가능 + 1인 1좌석 제한 버전

import math
from datetime import datetime, timedelta

import streamlit as st

# --------------------------
# 열람실 정보 (이름: 좌석 수)
# --------------------------
ROOMS = {
    "제1열람실-1": 184,
    "제1열람실-2": 188,
    "제1열람실-3": 80,
    "제1열람실-4": 72,
    "제2열람실(노트북)": 157,
    "제3열람실(노트북)": 120,
    "킹고존": 53,
    "research community": 12,
    "대학원라운지": 121,
    "학부열람실A": 183,
    "학부열람실B": 204,
}

# 한 행에 보여줄 좌석 개수 (열 수)
NUM_COLS = 20

# --------------------------
# 상태 / 타임아웃 / 패널티
# --------------------------
STATUS_EMPTY = "empty"        # 사용 가능 (초록)
STATUS_USING = "using"        # 사용 중 (파랑)
STATUS_BREAK = "break"        # 외출 중 (노랑)
STATUS_RELEASED = "released"  # 자동 반납 (회색)

BREAK_TIMEOUT_MIN = 20        # 외출 최대 시간 (분)
MAX_STRIKES = 3               # 패널티 한도
BAN_DURATION_HOURS = 24       # 패널티 초과 시 이용 제한 시간 (시간)


# --------------------------
# 유틸 함수
# --------------------------
def now():
    return datetime.now()


def format_time(t):
    if t is None:
        return "-"
    return t.strftime("%Y-%m-%d %H:%M:%S")


def init_state():
    """최초 실행 시 session_state 초기화"""
    # 열람실별 좌석 상태 초기화
    if "SEATS" not in st.session_state:
        st.session_state.SEATS = {}
        for room_name, seat_cnt in ROOMS.items():
            seats = {}
            for seat_id in range(1, seat_cnt + 1):
                seats[seat_id] = {
                    "status": STATUS_EMPTY,
                    "user_id": None,
                    "checked_in_at": None,
                    "break_started_at": None,
                    "reports": 0,
                    "last_released_at": None,
                }
            st.session_state.SEATS[room_name] = seats

    if "USERS" not in st.session_state:
        # USERS: { user_id: {"strikes": int, "ban_until": datetime or None} }
        st.session_state.USERS = {}

    if "selected_room" not in st.session_state:
        # 첫 번째 열람실을 기본값으로
        st.session_state.selected_room = list(ROOMS.keys())[0]

    if "selected_seat" not in st.session_state:
        st.session_state.selected_seat = None

    if "last_heartbeat" not in st.session_state:
        st.session_state.last_heartbeat = now()

    if "system_message" not in st.session_state:
        st.session_state.system_message = []


def get_seat_color(status):
    """좌석 상태에 따른 설명 (색상 + 의미)"""
    if status == STATUS_EMPTY:
        return "초록 / 사용 가능"
    if status == STATUS_USING:
        return "파랑 / 사용 중"
    if status == STATUS_BREAK:
        return "노랑 / 외출 중"
    if status == STATUS_RELEASED:
        return "회색 / 자동 반납"
    return "알 수 없음"


# --------------------------
# Penalty Engine
# --------------------------
def get_user_record(user_id):
    users = st.session_state.USERS
    if user_id not in users:
        users[user_id] = {"strikes": 0, "ban_until": None}
    return users[user_id]


def is_user_banned(user_id):
    user = get_user_record(user_id)
    if user["ban_until"] is None:
        return False
    return now() < user["ban_until"]


def apply_strike(user_id, reason=""):
    """패널티 1회 부여 + 필요 시 이용 제한"""
    user = get_user_record(user_id)
    user["strikes"] += 1

    msg = f"[패널티] 사용자 {user_id} strike 증가 → {user['strikes']}회"
    if reason:
        msg += f" (사유: {reason})"
    st.session_state.system_message.append(msg)

    if user["strikes"] >= MAX_STRIKES:
        user["ban_until"] = now() + timedelta(hours=BAN_DURATION_HOURS)
        st.session_state.system_message.append(
            f"[제한] 사용자 {user_id}는 {BAN_DURATION_HOURS}시간 동안 좌석 사용 제한"
        )


# --------------------------
# Helper: 1인 1좌석 체크
# --------------------------
def find_user_active_seat(user_id):
    """
    사용자가 이미 사용 중인 좌석이 있는지 전체 열람실에서 검색.
    using / break 상태만 '점유'로 봄.
    """
    for room_name, seats in st.session_state.SEATS.items():
        for seat_id, seat in seats.items():
            if seat["user_id"] == user_id and seat["status"] in (STATUS_USING, STATUS_BREAK):
                return room_name, seat_id, seat["status"]
    return None, None, None


def status_korean(status):
    if status == STATUS_USING:
        return "사용 중"
    if status == STATUS_BREAK:
        return "외출 중"
    if status == STATUS_EMPTY:
        return "사용 가능"
    if status == STATUS_RELEASED:
        return "자동 반납"
    return status


# --------------------------
# Seat Manager (room 단위)
# --------------------------
def force_release_seat(room_name, seat_id, reason="자동 반납"):
    """자동 반납 처리 (시간 초과 / 신고 등)"""
    seats = st.session_state.SEATS[room_name]
    seat = seats[seat_id]
    prev_user = seat["user_id"]

    seat["status"] = STATUS_RELEASED
    seat["user_id"] = None
    seat["checked_in_at"] = None
    seat["break_started_at"] = None
    seat["reports"] = 0
    seat["last_released_at"] = now()

    st.session_state.system_message.append(
        f"[반납] [{room_name}] {seat_id}번 좌석 {reason} 처리됨. (이전 사용자: {prev_user})"
    )


def check_in_seat(room_name, seat_id, user_id):
    """입실 / 착석"""
    if not user_id:
        st.session_state.system_message.append("❌ 사용자 ID를 입력하세요.")
        return

    if is_user_banned(user_id):
        st.session_state.system_message.append("❌ 이용 제한 중인 사용자입니다.")
        return

    # 1인 1좌석 제한: 이미 다른 좌석 사용 중인지 검사
    active_room, active_seat, active_status = find_user_active_seat(user_id)
    if active_room is not None:
        # 만약 지금 클릭한 좌석이 이미 사용 중인 그 좌석이면, 굳이 또 입실할 필요 없음
        if not (active_room == room_name and active_seat == seat_id):
            st.session_state.system_message.append(
                f"❌ 사용자 {user_id}는 이미 [{active_room}] {active_seat}번 좌석을 "
                f"'{status_korean(active_status)}' 상태로 이용 중입니다. 한 사람당 한 좌석만 사용 가능합니다."
            )
            return

    seats = st.session_state.SEATS[room_name]
    seat = seats[seat_id]

    # 사용 가능 상태: empty / released
    if seat["status"] not in [STATUS_EMPTY, STATUS_RELEASED]:
        if seat["user_id"] is not None and seat["user_id"] != user_id:
            st.session_state.system_message.append("❌ 이미 다른 사용자가 이용 중인 좌석입니다.")
        else:
            st.session_state.system_message.append("❌ 현재 상태에서는 입실할 수 없습니다.")
        return

    seat["status"] = STATUS_USING
    seat["user_id"] = user_id
    seat["checked_in_at"] = now()
    seat["break_started_at"] = None
    seat["reports"] = 0

    st.session_state.system_message.append(
        f"[입실] [{room_name}] {seat_id}번 좌석에 사용자 {user_id} 착석."
    )


def start_break(room_name, seat_id, user_id):
    """외출 시작"""
    seats = st.session_state.SEATS[room_name]
    seat = seats[seat_id]

    if seat["status"] != STATUS_USING:
        st.session_state.system_message.append("❌ 사용 중인 좌석이 아닙니다.")
        return

    if seat["user_id"] != user_id:
        st.session_state.system_message.append("❌ 본인 좌석이 아닙니다.")
        return

    seat["status"] = STATUS_BREAK
    seat["break_started_at"] = now()
    st.session_state.system_message.append(
        f"[외출] [{room_name}] {seat_id}번 좌석 사용자 {user_id} 외출 시작."
    )


def end_break(room_name, seat_id, user_id):
    """외출 후 복귀"""
    seats = st.session_state.SEATS[room_name]
    seat = seats[seat_id]

    if seat["status"] != STATUS_BREAK:
        st.session_state.system_message.append("❌ 외출 상태가 아닙니다.")
        return

    if seat["user_id"] != user_id:
        st.session_state.system_message.append("❌ 본인 좌석이 아닙니다.")
        return

    seat["status"] = STATUS_USING
    seat["break_started_at"] = None
    st.session_state.system_message.append(
        f"[복귀] [{room_name}] {seat_id}번 좌석 사용자 {user_id} 복귀."
    )


def check_out_seat(room_name, seat_id, user_id):
    """퇴실(사용자 자발적 종료) → 바로 사용 가능 상태로 전환"""
    seats = st.session_state.SEATS[room_name]
    seat = seats[seat_id]

    if seat["user_id"] != user_id:
        st.session_state.system_message.append("❌ 본인 좌석만 퇴실할 수 있습니다.")
        return

    # 퇴실 후 즉시 사용 가능 상태로 변경
    seat["status"] = STATUS_EMPTY
    seat["user_id"] = None
    seat["checked_in_at"] = None
    seat["break_started_at"] = None
    seat["reports"] = 0

    st.session_state.system_message.append(
        f"[퇴실] [{room_name}] {seat_id}번 좌석 사용자 {user_id} 퇴실 → 사용 가능 상태로 변경."
    )


def report_seat(room_name, seat_id):
    """자리 비움 신고"""
    seats = st.session_state.SEATS[room_name]
    seat = seats[seat_id]

    # 완전히 비어 있거나 이미 자동반납된 좌석은 신고 불가
    if seat["status"] in [STATUS_EMPTY, STATUS_RELEASED]:
        st.session_state.system_message.append("❌ 비어 있거나 이미 정리된 좌석은 신고할 수 없습니다.")
        return

    seat["reports"] += 1
    st.session_state.system_message.append(
        f"[신고] [{room_name}] {seat_id}번 좌석 신고 누적 {seat['reports']}회."
    )

    # 예: 신고 3회 이상 시 자동 반납 + 패널티
    if seat["reports"] >= 3 and seat["user_id"] is not None:
        apply_strike(seat["user_id"], reason="좌석 신고 누적 3회 이상")
        force_release_seat(room_name, seat_id, reason="신고 누적 자동 반납")


# --------------------------
# Timer & Automation (HEARTBEAT)
# --------------------------
def heartbeat():
    """외출시간 초과 검사 → 자동 반납 + 패널티"""
    now_t = now()

    for room_name, seats in st.session_state.SEATS.items():
        for seat_id, seat in seats.items():
            # 외출시간 초과
            if seat["status"] == STATUS_BREAK and seat["break_started_at"] is not None:
                elapsed = now_t - seat["break_started_at"]
                if elapsed > timedelta(minutes=BREAK_TIMEOUT_MIN):
                    if seat["user_id"]:
                        apply_strike(seat["user_id"], reason="외출시간 초과")
                    force_release_seat(room_name, seat_id, reason="외출시간 초과")

    st.session_state.last_heartbeat = now_t


# --------------------------
# Streamlit UI Layer
# --------------------------
def main():
    st.set_page_config(page_title="도서관 좌석 선점 방지 시스템", layout="wide")

    init_state()
    heartbeat()  # 매 실행마다 한 번 검사

    st.title("도서관 좌석 선점 방지 시스템")

    # 열람실 선택
    st.subheader("열람실 선택")
    room_names = list(ROOMS.keys())
    selected_room = st.selectbox(
        "열람실을 선택하세요.",
        room_names,
        index=room_names.index(st.session_state.selected_room),
    )
    st.session_state.selected_room = selected_room
    seat_count = ROOMS[selected_room]

    col_left, col_right = st.columns([2, 1])

    # ------------------------------
    # 좌측: 좌석 그리드
    # ------------------------------
    with col_left:
        st.markdown(f"### [{selected_room}] 좌석 현황 (총 {seat_count}석)")

        seats = st.session_state.SEATS[selected_room]
        num_rows = math.ceil(seat_count / NUM_COLS)

        for row in range(num_rows):
            cols = st.columns(NUM_COLS)
            for i in range(NUM_COLS):
                seat_id = row * NUM_COLS + i + 1
                if seat_id > seat_count:
                    # 실제 좌석 수보다 많아지는 칸은 비워두기
                    cols[i].markdown("")
                    continue

                seat = seats[seat_id]
                status = seat["status"]
                label = f"{seat_id}"

                # 상태별 간단 아이콘
                if status == STATUS_EMPTY:
                    label += " ✅"
                elif status == STATUS_USING:
                    label += " 🧑‍💻"
                elif status == STATUS_BREAK:
                    label += " ☕"
                elif status == STATUS_RELEASED:
                    label += " ↩"

                if cols[i].button(label, key=f"{selected_room}_seat_{seat_id}"):
                    st.session_state.selected_seat = seat_id

        st.caption(
            "✅: 사용 가능 / 🧑‍💻: 사용 중 / ☕: 외출 중 / ↩: 자동 반납"
        )

    # ------------------------------
    # 우측: 좌석 상세 + 기능
    # ------------------------------
    with col_right:
        st.markdown("### 선택한 좌석 정보")

        selected_seat = st.session_state.selected_seat
        if selected_seat is None or selected_seat > seat_count:
            st.info("좌석을 하나 클릭하세요.")
        else:
            seat = seats[selected_seat]
            st.markdown("---")
            st.markdown(f"**열람실:** {selected_room}")
            st.markdown(f"**좌석 번호:** {selected_seat}")
            st.markdown(f"**상태:** {seat['status']} ({get_seat_color(seat['status'])})")
            st.markdown(f"**사용자:** {seat['user_id']}")
            st.markdown(f"**입실 시간:** {format_time(seat['checked_in_at'])}")
            st.markdown(f"**외출 시작:** {format_time(seat['break_started_at'])}")
            st.markdown(f"**신고 누적:** {seat['reports']}회")
            st.markdown("---")

            user_id = st.text_input("사용자 ID 입력", key="user_input")

            col_a, col_b = st.columns(2)
            col_c, col_d = st.columns(2)
            col_e, col_f = st.columns(2)

            if col_a.button("입실(착석)"):
                check_in_seat(selected_room, selected_seat, user_id)
            if col_b.button("외출"):
                start_break(selected_room, selected_seat, user_id)
            if col_c.button("복귀"):
                end_break(selected_room, selected_seat, user_id)
            if col_d.button("퇴실"):
                check_out_seat(selected_room, selected_seat, user_id)
            if col_e.button("신고"):
                report_seat(selected_room, selected_seat)
            if col_f.button("자동반납 테스트(HEARTBEAT)"):
                heartbeat()
                st.session_state.system_message.append(
                    "[테스트] HEARTBEAT 수동 실행."
                )

        st.markdown("---")
        st.subheader("패널티 현황 조회")
        query_id = st.text_input("조회할 사용자 ID", key="penalty_query")
        if st.button("조회"):
            if query_id:
                rec = get_user_record(query_id)
                st.write(f"사용자: {query_id}")
                st.write(f"Strikes: {rec['strikes']}회")
                if rec["ban_until"] and now() < rec["ban_until"]:
                    st.write(f"좌석 사용 제한 중 (해제 예정: {format_time(rec['ban_until'])})")
                else:
                    st.write("좌석 사용 제한: 없음")
            else:
                st.warning("사용자 ID를 입력하세요.")

        st.markdown("---")
        st.subheader("시스템 상태")
        st.write(f"현재 시간: {format_time(now())}")
        st.write(f"마지막 HEARTBEAT: {format_time(st.session_state.last_heartbeat)}")

        st.markdown("---")
        st.subheader("시스템 메시지 로그 (최근 10개)")
        for msg in st.session_state.system_message[-10:]:
            st.write("• " + msg)


if __name__ == "__main__":
    main()
