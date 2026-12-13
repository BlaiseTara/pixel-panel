from __future__ import annotations

import unittest

from pixel_panel.notifications import parse_notifications


SAMPLE = """\
Current Notification Manager state:
  Notification List:
    NotificationRecord(0x111: pkg=android user=UserHandle{-1} id=32 tag=null importance=1 key=-1|android|32|null|1000: Notification(channel=USB shortcut=null flags=ONGOING_EVENT))
      flags=ONGOING_EVENT
      notification=
            extras={
                android.title=String (Charging this device via USB)
                android.text=String (Tap for more options.)
            }
    NotificationRecord(0x222: pkg=com.example.chat user=UserHandle{0} id=7 tag=null importance=3 key=0|com.example.chat|7|null|10123: Notification(channel=messages shortcut=null flags=[]))
      flags=
      notification=
            extras={
                android.title=String (Ada)
                android.text=String (Are we still on for lunch?)
            }
    NotificationRecord(0x333: pkg=com.android.systemui user=UserHandle{0} id=9 tag=null importance=2 key=0|com.android.systemui|9|null|1000: Notification(channel=sys shortcut=null flags=[]))
      notification=
            extras={
                android.title=String (System thing)
                android.text=String (Ignore me)
            }
"""


class NotificationParserTests(unittest.TestCase):
    def test_parses_user_notification_only(self) -> None:
        items = parse_notifications(SAMPLE)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item.package, "com.example.chat")
        self.assertEqual(item.title, "Ada")
        self.assertEqual(item.text, "Are we still on for lunch?")
        self.assertTrue(item.key.startswith("0|com.example.chat|7"))

    def test_empty_dump(self) -> None:
        self.assertEqual(parse_notifications("Current Notification Manager state:\n  Notification List:\n"), [])


if __name__ == "__main__":
    unittest.main()
