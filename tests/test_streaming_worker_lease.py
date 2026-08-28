"""Chỉ MỘT worker được sở hữu decoder state của streaming STT.

Vì sao cần: decoder state nằm trong RAM tiến trình. Hai worker cùng đọc một consumer group
thì audio của CÙNG một câu nói bị chia cho hai decoder độc lập — ra hai utterance_id, hai
hàng transcript cho một lượt nói, và thứ tự lộn xộn. Thực tế đã đo được 3 worker cùng sống.

Test chạy trên Redis THẬT (lease dựa vào Lua atomic của redis-py, FakeRedis không mô phỏng
được). Không có Redis thì skip, không dựng bản giả nửa vời rồi tưởng là đã kiểm.
"""

from __future__ import annotations

import time

import pytest

import scripts.streaming_stt_worker as worker


@pytest.fixture
def redis_that():
    import redis as redis_lib

    client = redis_lib.Redis(host="localhost", port=6379, socket_connect_timeout=1)
    try:
        client.ping()
    except Exception:
        pytest.skip("Cần Redis thật cho test lease (docker compose up -d redis)")
    client.delete(worker.WORKER_LEADER_LOCK_KEY)
    yield client
    client.delete(worker.WORKER_LEADER_LOCK_KEY)


def test_worker_thu_hai_khong_gianh_duoc_lease(redis_that):
    """§21.16 — worker B khởi động khi A đang chạy thì KHÔNG được nhận quyền sở hữu."""
    lease_a = worker.acquire_active_consumer_lease(redis_that)
    assert lease_a is not None, "worker đầu tiên phải giành được lease"

    lease_b = worker.acquire_active_consumer_lease(redis_that)

    assert lease_b is None, "worker thứ hai phải ở standby, không được đụng vào decoder state"
    lease_a.release()


def test_worker_thu_hai_nhan_duoc_lease_sau_khi_a_nha(redis_that):
    """Bàn giao sạch: A tắt đúng cách thì B tiếp quản ngay, không phải chờ hết TTL."""
    lease_a = worker.acquire_active_consumer_lease(redis_that)
    assert lease_a is not None
    lease_a.release()

    lease_b = worker.acquire_active_consumer_lease(redis_that)

    assert lease_b is not None
    lease_b.release()


def test_lease_co_ttl_nen_worker_chet_khong_khoa_vinh_vien(redis_that):
    """§21.17 — worker bị SIGKILL không kịp nhả lease; TTL phải tự dọn.

    Đây là lý do KHÔNG được dùng `SET key worker_id` trần: mất TTL thì một lần crash là
    streaming STT chết vĩnh viễn cho tới khi có người xoá key bằng tay.
    """
    lease_a = worker.acquire_active_consumer_lease(redis_that)
    assert lease_a is not None

    ttl = redis_that.ttl(worker.WORKER_LEADER_LOCK_KEY)

    assert 0 < ttl <= worker.WORKER_LEADER_LOCK_TTL_SECONDS
    lease_a.release()


def test_lease_het_han_thi_worker_khac_tiep_quan(redis_that):
    """Mô phỏng worker chết: hết hạn key rồi worker khác phải nhận được quyền."""
    lease_a = worker.acquire_active_consumer_lease(redis_that)
    assert lease_a is not None
    # Ép lease hết hạn ngay thay vì chờ 30 giây thật.
    redis_that.pexpire(worker.WORKER_LEADER_LOCK_KEY, 50)
    time.sleep(0.2)

    lease_b = worker.acquire_active_consumer_lease(redis_that)

    assert lease_b is not None, "lease của worker đã chết phải được thu hồi sau TTL"
    lease_b.release()


def test_worker_khong_the_nha_lease_cua_worker_khac(redis_that):
    """Chống 'B xoá lease mà A vừa gia hạn' — release phải kiểm token sở hữu."""
    from redis.exceptions import LockError

    lease_a = worker.acquire_active_consumer_lease(redis_that)
    assert lease_a is not None
    gia_mao = redis_that.lock(
        worker.WORKER_LEADER_LOCK_KEY,
        timeout=worker.WORKER_LEADER_LOCK_TTL_SECONDS,
        thread_local=False,
    )

    with pytest.raises(LockError):
        gia_mao.release()

    assert redis_that.get(worker.WORKER_LEADER_LOCK_KEY) is not None, "lease của A vẫn phải còn"
    lease_a.release()


def test_chu_so_huu_gia_han_duoc_lease_cua_chinh_minh(redis_that):
    """Renew an toàn: A còn sống thì extend thành công và TTL được đẩy lại."""
    lease_a = worker.acquire_active_consumer_lease(redis_that)
    assert lease_a is not None
    redis_that.pexpire(worker.WORKER_LEADER_LOCK_KEY, 2_000)

    assert lease_a.extend(worker.WORKER_LEADER_LOCK_TTL_SECONDS, replace_ttl=True) is True
    assert redis_that.ttl(worker.WORKER_LEADER_LOCK_KEY) > 2
    lease_a.release()
