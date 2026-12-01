from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from miniapp_api.demo_seed import DEMO_GUARDIAN_OPENID, seed
from miniapp_api.server import APIContext, AppService


class ReviewSeedTest(unittest.TestCase):
    def test_review_seed_creates_bound_fake_guardian_and_child(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            seed(
                root,
                "review-teacher-pass",
                "review-student-pass",
                slug="review",
                teacher_username="review_teacher",
                student_username="review_student",
                review_mode=True,
            )

            platform_db = root / "platform.db"
            conn = sqlite3.connect(platform_db)
            conn.row_factory = sqlite3.Row
            try:
                profile = conn.execute(
                    """SELECT display_name, grade, school
                       FROM student_profiles WHERE id=1"""
                ).fetchone()
                link = conn.execute(
                    """SELECT db_slug, user_id, username, local_student_id,
                              teacher_username, active
                       FROM guardian_wechat_links
                       WHERE openid=?""",
                    (DEMO_GUARDIAN_OPENID,),
                ).fetchone()
                binding = conn.execute(
                    """SELECT db_slug, user_id, username
                       FROM wechat_bindings WHERE openid=?""",
                    (DEMO_GUARDIAN_OPENID,),
                ).fetchone()
            finally:
                conn.close()

            self.assertIsNotNone(profile)
            self.assertEqual(profile["display_name"], "演示学生甲")
            self.assertIsNotNone(link)
            self.assertEqual(link["db_slug"], "review")
            self.assertEqual(link["user_id"], 2)
            self.assertEqual(link["username"], "review_student")
            self.assertEqual(link["local_student_id"], 10)
            self.assertEqual(link["teacher_username"], "review_teacher")
            self.assertEqual(link["active"], 1)
            self.assertIsNotNone(binding)
            self.assertEqual(binding["db_slug"], "review")
            self.assertEqual(binding["user_id"], 2)
            self.assertEqual(binding["username"], "review_student")

            scores_db = root / "teachers" / "review" / "scores.db"
            conn = sqlite3.connect(scores_db)
            try:
                score_count = conn.execute(
                    "SELECT COUNT(*) FROM scores WHERE student_id=10"
                ).fetchone()[0]
                feedback_count = conn.execute(
                    """SELECT COUNT(*) FROM course_feedback
                       WHERE status='published'"""
                ).fetchone()[0]
                recipient_count = conn.execute(
                    """SELECT COUNT(*) FROM course_feedback_recipients
                       WHERE student_id=10"""
                ).fetchone()[0]
                charge_count = conn.execute(
                    "SELECT COUNT(*) FROM lesson_charges WHERE student_id=10"
                ).fetchone()[0]
                pricing = conn.execute(
                    """SELECT default_lesson_fee, billing_mode
                       FROM one_to_one_students WHERE id=30"""
                ).fetchone()
            finally:
                conn.close()
            self.assertGreater(score_count, 0)
            self.assertGreaterEqual(feedback_count, 3)
            self.assertGreaterEqual(recipient_count, 3)
            self.assertGreaterEqual(charge_count, 2)
            self.assertEqual(pricing[0], 120)
            self.assertEqual(pricing[1], "按次")

            service = AppService(
                APIContext(
                    db_path=root / "teachers" / "review" / "scores.db",
                    token_secret=b"review-test-secret",
                    data_root=root,
                    platform_db_path=platform_db,
                    roster_path=root / "teachers.json",
                )
            )
            report = service.semester_report(
                {
                    "id": 2,
                    "username": "review_student",
                    "role": "student",
                    "student_id": 10,
                    "org_id": None,
                    "login_method": "wechat_guardian",
                    "demo_mode": True,
                    "db_slug": "review",
                },
                10,
            )
            self.assertGreaterEqual(len(report["feedback"]), 3)
            self.assertIn("二次函数", report["feedback"][0]["content"])

            roster = json.loads((root / "teachers.json").read_text(encoding="utf-8"))
            self.assertTrue(roster["teachers"][0]["review_mode"])


if __name__ == "__main__":
    unittest.main()
