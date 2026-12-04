from imocam.instance import acquire_instance_lock


def test_second_instance_is_refused(tmp_path):
    first = acquire_instance_lock(tmp_path)
    assert first is not None
    assert acquire_instance_lock(tmp_path) is None
    first.close()
    again = acquire_instance_lock(tmp_path)
    assert again is not None
    again.close()
