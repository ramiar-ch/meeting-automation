import subprocess

from zoom_scheduler.notifier.base import escape_applescript, scrub_notification
from zoom_scheduler.notifier.mac import MacNotifier


def test_notifications_drop_passcode_urls_and_escape_quotes():
    scrubbed = scrub_notification('Join https://zoom.us/j/111?pwd=secret-pass now')
    assert "pwd=" not in scrubbed
    assert "secret-pass" not in scrubbed
    assert escape_applescript('Say "hi"\\\nthere') == 'Say \\"hi\\"\\\\ there'


def test_mac_notifier_sends_a_scrubbed_script(monkeypatch):
    calls = []

    def fake_run(command, **_kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr("zoom_scheduler.notifier.mac.subprocess.run", fake_run)
    MacNotifier().notify('Say "hi"', "https://zoom.us/j/1?pwd=secret-pass")

    script = calls[0][2]
    assert script.startswith("display notification ")
    assert "pwd=" not in script
    assert "secret-pass" not in script
    assert '\\"hi\\"' in script
