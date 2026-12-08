from imocam.instance import acquire_instance_lock


def test_second_instance_is_refused(tmp_path):
    first = acquire_instance_lock(tmp_path)
    assert first is not None
    assert acquire_instance_lock(tmp_path) is None
    first.close()
    again = acquire_instance_lock(tmp_path)
    assert again is not None
    again.close()


def test_wait_for_lock_retries_until_free(tmp_path):
    from imocam.instance import wait_for_instance_lock
    first = acquire_instance_lock(tmp_path)
    waits = []

    def sleep(s):  # the old instance exits while the new one waits
        waits.append(s)
        if len(waits) == 3:
            first.close()
    lock = wait_for_instance_lock(tmp_path, timeout=20, sleep=sleep)
    assert lock is not None and len(waits) == 3
    lock.close()


def test_wait_for_lock_gives_up(tmp_path):
    from imocam.instance import wait_for_instance_lock
    first = acquire_instance_lock(tmp_path)
    assert wait_for_instance_lock(tmp_path, timeout=2, sleep=lambda s: None) is None
    first.close()
