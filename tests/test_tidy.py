import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import arrange  # noqa: E402
import tidy  # noqa: E402


def plan(root, ask, agree=lambda items, text: True):
    return tidy.plan(root, ask=ask, agree=agree)


class Preview(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve() / "Work"
        self.root.mkdir()
        patch = mock.patch.object(tidy, "SAVED", Path(self.temp.name) / "saved.json")
        patch.start()
        self.addCleanup(patch.stop)

    def make(self, *names):
        for name in names:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x")

    def groups(self):
        return [(item["where"], item["names"]) for item in tidy.look(self.root)["items"]]

    def test_look_alikes_become_one_line(self):
        self.make(*[f"IMG_{number}.HEIC" for number in range(100, 200)], "Plan v1.docx", "Plan v2 FINAL.docx", "logo.ai",
                  "logo.svg")
        self.assertEqual(sorted(len(names) for _, names in self.groups()), [2, 2, 100])

    def test_years_and_days_are_not_look_alikes(self):
        self.make("Northstar 2024 recap.mov", "Northstar 2025 recap.mov", "Day 1 talk.mov", "Day 2 talk.mov")
        self.assertEqual(len(self.groups()), 4)

    def test_a_cameras_count_is_not_a_year(self):
        self.make("IMG_2041.HEIC", "IMG 2042.HEIC", "IMG_1999.HEIC", "C2024.MP4", "C0001.MP4", "BBQ 2024.pdf", "BBQ 2025.pdf",
                  "P2024.pdf", "P2025.pdf")
        self.assertEqual(sorted(len(names) for _, names in self.groups()), [1, 1, 1, 1, 2, 3])

    def test_copies_and_side_files_stay_with_their_photo(self):
        self.make("IMG_2041.CR3", "IMG_2041.xmp", "IMG_2041 (1).CR3", "IMG_0001.CR3", "IMG_0001.xmp", "IMG_0007.MOV")
        self.assertEqual(sorted(len(names) for _, names in self.groups()), [1, 5])

    def test_photos_and_video_from_one_camera_stay_apart(self):
        self.make("IMG_1.JPG", "IMG_2.MOV")
        self.assertEqual(len(self.groups()), 2)

    def test_cards_websites_and_projects_stay_whole(self):
        self.make("Cam A/PRIVATE/M4ROOT/CLIP/C0001.MP4", "Shop/index.html", "Shop/css/a.css", "Film/film.prproj",
                  "Film/clips/a.mov", "Code/.git/config", "Code/a.py", "Pictures.photoslibrary/a/b.jpg")
        items = {item["names"][0]: item["why"] for item in tidy.look(self.root)["items"]}
        self.assertEqual(items, {"Cam A": "camera card", "Shop": "website or code", "Film": "edit project",
                                 "Code": "website or code", "Pictures.photoslibrary": "one item on a Mac"})

    def test_the_macs_hidden_notes_on_an_exfat_drive_do_not_hide_a_card(self):
        self.make("Cam A/PRIVATE/M4ROOT/CLIP/C0001.MP4", "Cam A/._PRIVATE", "Cam A/.DS_Store", "Trip/._old.prproj", "Trip/a.jpg")
        items = {item["names"][0]: item["why"] for item in tidy.look(self.root)["items"]}
        self.assertEqual(items, {"Cam A": "camera card", "Trip": ""})

    def test_a_dated_folder_is_not_a_card(self):
        self.make("20250314/talk.mov", "20250314/lunch.jpg")
        self.assertEqual(len(self.groups()), 2)

    def test_a_persons_private_folder_is_not_a_card(self):
        self.make("Private/diary.docx", "Private/passport.pdf")
        self.assertEqual([where for where, _ in self.groups()], ["Private", "Private"])

    def test_a_card_or_website_cannot_be_chosen(self):
        self.make("index.html", "css/a.css")
        with self.assertRaises(tidy.Trouble):
            plan(self.root, ask=self.fail)
        card = self.root.parent / "Cam" / "PRIVATE" / "M4ROOT"
        card.mkdir(parents=True)
        with self.assertRaises(tidy.Trouble):
            plan(card, ask=self.fail)

    def test_a_card_among_hundreds_of_hidden_files_is_still_a_card(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "backup"
            (root / "DCIM" / "100CANON").mkdir(parents=True)
            (root / "DCIM" / "100CANON" / "A.MOV").write_text("x")
            for number in range(401):
                (root / f".m{number}").write_text("")
            with self.assertRaises(tidy.Trouble):
                tidy.refuse_one_piece(root)

    def test_a_linked_card_folder_still_counts(self):
        with tempfile.TemporaryDirectory() as folder:
            root, elsewhere = Path(folder) / "backup", Path(folder) / "elsewhere"
            (root / "DCIM").mkdir(parents=True)
            elsewhere.mkdir()
            (root / "PRIVATE").symlink_to(elsewhere)
            (root / ".broken").symlink_to(root / "nowhere")
            with self.assertRaises(tidy.Trouble):
                tidy.refuse_one_piece(root)

    def test_a_card_folder_that_cannot_be_checked_still_counts(self):
        def entry(name, answer):
            one = mock.Mock(is_dir=mock.Mock(side_effect=answer))
            one.name = name
            return one

        for answer, whole in (([PermissionError("locked")], True), ([OSError("gone")], False)):
            with tempfile.TemporaryDirectory() as folder, mock.patch.object(tidy.os, "scandir") as listing:
                listing.return_value.__enter__.side_effect = lambda answer=answer: iter(
                    [entry("DCIM", [True]), entry("PRIVATE", list(answer)), entry(".shortcut", [PermissionError("locked")])])
                root = Path(folder) / "backup"
                with mock.patch.object(tidy.os.path, "ismount", return_value=True):
                    if whole:
                        self.assertRaises(tidy.Trouble, tidy.refuse_one_piece, root)
                    else:
                        tidy.refuse_one_piece(root)

    def test_a_large_camera_card_is_refused_without_stating_every_child(self):
        card = self.root.parent / "100CANON"
        card.mkdir()
        for n in range(405):
            (card / f"IMG_{n:04d}.JPG").write_text("x")
        real_lstat = Path.lstat
        child_lstats = []

        def tracked_lstat(path):
            if path.parent == card:
                child_lstats.append(path)
            return real_lstat(path)

        with mock.patch.object(Path, "lstat", tracked_lstat):
            with self.assertRaisesRegex(tidy.Trouble, "camera card"):
                tidy.refuse_one_piece(card)
        self.assertEqual(child_lstats, [])

        # A large plain folder is allowed and also does not stat every child.
        dump = self.root.parent / "Photos"
        dump.mkdir()
        for n in range(405):
            (dump / f"IMG_{n:04d}.JPG").write_text("x")
        dump_lstats = []

        def tracked_dump_lstat(path):
            if path.parent == dump:
                dump_lstats.append(path)
            return real_lstat(path)

        with mock.patch.object(Path, "lstat", tracked_dump_lstat):
            tidy.refuse_one_piece(dump)
        self.assertEqual(dump_lstats, [])

    def test_vague_folders_are_opened_and_clear_ones_kept(self):
        self.make("New Folder/IMG_1.jpg", "New Folder/IMG_2.jpg", "Cottage/IMG_1.jpg", "Cottage/IMG_2.jpg")
        self.assertEqual(sorted(self.groups()), [("", ["Cottage"]), ("New Folder", ["IMG_1.jpg", "IMG_2.jpg"])])

    def test_every_file_is_counted_once(self):
        self.make("a.pdf", "b/c.pdf", "b/d.txt", "b/e/f.mov", "g/PRIVATE/x/1.mp4", "g/PRIVATE/x/2.mp4", ".hidden")
        self.assertEqual(sum(item["count"] for item in tidy.look(self.root)["items"]), 6)

    def test_shortcuts_are_left_alone(self):
        self.make("a.pdf")
        os.symlink(self.root.parent, self.root / "loop")
        self.assertEqual(tidy.look(self.root)["left"], ["loop"])

    def test_the_model_is_not_asked_about_obvious_things(self):
        self.make("zoom.pkg", "Screenshot 2025-02-11 at 9.png", "untitled.txt")
        result = plan(self.root, ask=self.fail, agree=self.fail)
        self.assertEqual(sorted(item["folder_to"] for item in result["items"]), ["Installers", "Screenshots", "To Sort"])

    def test_nothing_is_sent_without_a_yes(self):
        self.make("a plan.pdf")
        with self.assertRaises(tidy.Trouble):
            plan(self.root, ask=self.fail, agree=lambda items, text: False)
        for answer in ("", "n", "what"):
            with mock.patch("builtins.input", return_value=answer), mock.patch.object(tidy, "ask_ergo", self.fail), \
                    mock.patch.object(sys, "argv", ["tidy.py", "--made-up", str(self.root)]), mock.patch("builtins.print"):
                self.assertEqual(tidy.main(), 1)

    def test_a_real_folder_is_never_sent(self):
        self.make("a plan.pdf")
        with mock.patch("builtins.input", return_value="y"), mock.patch.object(tidy, "ask_ergo", self.fail), \
                mock.patch.object(sys, "argv", ["tidy.py", str(self.root)]), mock.patch("builtins.print"):
            self.assertEqual(tidy.main(), 1)
        with self.assertRaises(tidy.Trouble):  # and code that forgets to ask sends nothing
            tidy.plan(self.root, ask=self.fail)

    def test_different_years_in_dates_and_short_years_stay_apart(self):
        self.make("20240101 talk.mov", "20250101 talk.mov", "Event 24 recap.mov", "Event 25 recap.mov")
        self.assertEqual(len(self.groups()), 4)

    def test_a_run_of_numbers_through_the_twenties_is_one_line(self):
        self.make(*[f"clip {number}.mov" for number in range(1, 41)])
        self.assertEqual(len(self.groups()), 1)

    def test_two_days_of_one_year_stay_apart_but_phone_photos_do_not(self):
        self.make("20250314 talk.mov", "20250315 talk.mov", "IMG_20250314_1200.jpg", "IMG_20250315_1300.jpg")
        self.assertEqual(sorted(len(names) for _, names in self.groups()), [1, 1, 2])

    def test_an_installer_is_settled_apart_from_its_manual(self):
        self.make("Setup guide.pkg", "Setup guide.pdf")
        result = plan(self.root, ask=lambda text: ("Manuals: 1", 1, 1))
        self.assertEqual(sorted(item["folder_to"] for item in result["items"]), ["Installers", "Manuals"])

    def test_a_job_number_is_not_a_card(self):
        self.make("204518/brief.docx", "204518/quote.pdf", "204519/clip.mov")
        why = {item["names"][0]: item["why"] for item in tidy.look(self.root)["items"]}
        self.assertEqual(why, {"brief.docx": "", "quote.pdf": "", "204519": "camera card"})
        self.make("204518/Work/zoom.pkg")
        self.assertTrue(plan(self.root / "204518" / "Work", ask=self.fail)["items"])

    def test_a_part_of_a_website_cannot_be_chosen(self):
        self.make("Shop/index.html", "Shop/css/deep/a.css")
        with self.assertRaises(tidy.Trouble):
            plan(self.root / "Shop/css/deep", ask=self.fail)

    def test_a_page_saved_in_downloads_does_not_stop_its_folders(self):
        self.make("Downloads/index.html", "Downloads/trip/zoom.pkg")
        with mock.patch.object(Path, "home", return_value=self.root):
            self.assertTrue(plan(self.root / "Downloads/trip", ask=self.fail)["items"])

    def test_a_loose_file_can_clash_with_one_in_a_kept_folder(self):
        self.make("Cottage/IMG_1.jpg", "New Folder/IMG_1.jpg")
        with mock.patch.object(tidy, "keep_apart"):
            result = plan(self.root, ask=lambda text: ("Photos/Cottage: 1, 2", 1, 1))
        self.assertEqual(tidy.clashes(result["items"]), ["Photos/Cottage/IMG_1.jpg"])

    def test_a_huge_day_number_is_harmless(self):
        self.assertLess(len(tidy.words_of("Day 202512231230")), 40)

    def test_a_line_number_is_not_proof_of_a_year(self):
        names = [f"{a}{b} plan.pdf" for a in ("red", "blue", "pink", "gold", "grey") for b in ("cat", "dog", "fox", "owl", "bee", "ant")]
        self.make(*names)
        self.assertEqual(plan(self.root, ask=lambda text: ("Event_2025: 1-30", 1, 1))["years"], ["Event_2025"])

    def test_an_edit_project_cannot_be_chosen(self):
        self.make("film.prproj", "clips/a.mov")
        with self.assertRaises(tidy.Trouble):
            plan(self.root, ask=self.fail)

    def test_an_installer_that_is_a_folder_is_settled_here(self):
        self.make("Setup.pkg/Contents/a")
        self.assertEqual(plan(self.root, ask=self.fail)["items"][0]["folder_to"], "Installers")

    def test_shortcuts_in_a_kept_folder_travel_with_it(self):
        self.make("Cottage/IMG_1.jpg")
        os.symlink("../x", self.root / "Cottage" / "link")
        found = tidy.look(self.root)
        self.assertEqual((found["left"], found["items"][0]["links"]), ([], 1))

    def test_a_file_and_a_folder_of_one_name_clash(self):
        kept = {"folder": True, "names": ["Report.pdf"], "folder_to": "All"}
        loose = {"folder": False, "names": ["report.pdf"], "folder_to": "All"}
        inside = {"folder": False, "names": ["a.txt"], "folder_to": "All/report.pdf"}
        self.assertEqual(len(tidy.clashes([kept, loose])), 1)
        self.assertEqual(len(tidy.clashes([loose, inside])), 1)
        self.assertEqual(tidy.clashes([kept, inside]), [])

    def test_nothing_changes_on_the_disk(self):
        self.make("a plan.pdf", "b/zoom.pkg", "c.txt")
        before = sorted(str(path) for path in self.root.rglob("*"))
        tidy.render(self.root, plan(self.root, ask=lambda text: ("Plans: 1-9", 1, 1)))
        self.assertEqual(sorted(str(path) for path in self.root.rglob("*")), before)

    def test_the_same_folder_is_not_paid_for_twice(self):
        self.make("a plan.pdf")
        plan(self.root, ask=lambda text: ("Plans: 1", 10, 10))
        again = plan(self.root, ask=self.fail)
        self.assertEqual((again["items"][0]["folder_to"], again["tokens"]), ("Plans", [0, 0]))
        self.assertEqual(tidy.SAVED.stat().st_mode & 0o777, 0o600)

    def test_a_poor_answer_is_not_kept(self):
        self.make("a plan.pdf")
        self.assertEqual(plan(self.root, ask=lambda text: ("Sorry", 1, 1))["unsure"], 1)
        self.assertEqual(plan(self.root, ask=lambda text: ("Plans: 1", 1, 1))["unsure"], 0)

    def test_left_out_or_doubled_items_go_to_to_sort(self):
        items = [{"names": [name], "folder": False, "count": 1, "why": ""} for name in "abcd"]
        places, unsure = tidy.read_answer("One: 1, 2\nTwo: 2\nThree: 4, 99\n? Is this one of: 4", items)
        self.assertEqual((places, unsure), (["One", "To Sort", "To Sort", "Three"], 2))

    def places(self, answer):
        result = plan(self.root, ask=lambda text: (answer, 1, 1))
        found = {}
        for item in result["items"]:
            for name in item["names"]:
                source = f"{item['where']}/{name}".strip("/")
                found[source] = tidy.target(item["folder_to"], item) if item["folder"] else item["folder_to"]
        return found

    def test_folders_in_an_event_carry_its_name_and_kind(self):
        self.make("a talk.mov", "b stage.jpg", "c recap.mov", "d run of show.xlsx", "e music.wav", "f menu.pdf",
                  "Cam A/PRIVATE/M4ROOT/CLIP/C0001.MP4")
        at = self.places("Northstar_2025_Baycity/Day 1/Interviews: 1\nNorthstar_2025_Baycity/Day 1: 2\n"
                         "Northstar_2025_Baycity/Recap: 3\nNorthstar_2025_Baycity/Run of Show: 4\nNorthstar_2025_Baycity/Sound: 5\n"
                         "Harbor_Cafe/Harbor_Cafe_Menus: 6\nNorthstar_2025_Baycity/Raw: 7")
        top = "Northstar_2025_Baycity"
        self.assertEqual(at, {
            "a talk.mov": f"{top}/{top}_Day1/{top}_Video_Day1_Interviews", "b stage.jpg": f"{top}/{top}_Day1",
            "c recap.mov": f"{top}/{top}_Video_Edited_Recap", "d run of show.xlsx": f"{top}/{top}_Run_Of_Show",
            "e music.wav": f"{top}/{top}_Audio", "f menu.pdf": "Harbor_Cafe/Harbor_Cafe_Menus",
            "Cam A": f"{top}/{top}_Video_RawFootage/{top}_Video_RawFootage_Cam_A"})

    def test_event_names_stay_the_same_the_second_time(self):
        top = "Northstar_2025_Baycity"
        for kinds, below in (({"video"}, ["Day 1", "Panel Discussions"]), ({"video"}, ["Recap"]), ({"card"}, ["Day_2"]),
                             ({"photo"}, ["Photos", "Day 1"]), ({"file"}, ["Run of Show"]), ({"video", "photo"}, ["Day 3"])):
            once = tidy.full_name(top, below, kinds)
            self.assertTrue(once.startswith(top + "_"), once)
            self.assertEqual(tidy.full_name(top, [once], kinds), once)

    def test_an_event_folder_that_was_named_before_is_left_as_it_is(self):
        self.root = self.root.rename(self.root.parent / "Northstar_2024_Harbor")
        self.make("Northstar_2024_Harbor_README.txt", "main edit.prproj", "loose talk.mov",
                  "Northstar_2024_Audio_Music/one.mp3", "Northstar_2024_Audio_Music/two song.mp3",
                  "Northstar_2024_Audio_Music/Northstar_2024_Audio_Music_README.txt",
                  "Northstar_2024_Raw/Northstar_2024_Raw_Card_1/DCIM/100CANON/C1.MOV",
                  "Northstar_2024_Raw/Northstar_2024_Raw_Card_1/Northstar_2024_Raw_Card_1_README.txt",
                  "Northstar_2024_Raw/Northstar_2024_Raw_Card_2/129_PANA/P1.MOV",
                  "Northstar_2024_Raw/Northstar_2024_Raw_Card_2/Northstar_2024_Raw_Card_2_README.txt",
                  "Northstar_2024_Raw/Northstar_2024_Raw_README.txt")
        items = {item["names"][0]: item["why"] for item in tidy.look(self.root)["items"]}
        self.assertEqual(items, {"loose talk.mov": "", "main edit.prproj": "", "Northstar_2024_Audio_Music": "",
                                 "Northstar_2024_Raw_Card_1": "camera card", "Northstar_2024_Raw_Card_2": "camera card"})
        for top in ("", "Northstar_2024_Harbor/"):  # an answer that puts the event inside itself means the same
            sent = []
            result = plan(self.root, ask=lambda text: (sent.append(text), (f"{top}Day 1: 1", 1, 1))[1])
            self.assertEqual(sent[0].splitlines()[1:], ["[top]", "1 loose talk.mov"])  # the rest is in order
            moves, stays = arrange.plan_moves(self.root, result)
            self.assertEqual([(one["from"], one["to"]) for one in moves],
                             [("loose talk.mov", "Northstar_2024_Harbor_Video_Day1/loose talk.mov")])
            self.assertEqual(stays, [])
            tidy.SAVED.unlink()

    def test_an_event_in_order_on_a_drive_is_left_alone_and_its_loose_files_are_not(self):
        self.make("Northstar_2024_Harbor/Northstar_2024_Video_Rivera/a.mov", "Northstar_2024_Harbor/loose.mov",
                  "Northstar_2024_Harbor/stuff/b.mov", "Northstar_2025_Audio/c.mp3",
                  "Projects/Northstar_2024_Baycity/Northstar_2024_Video/odd name/d.mov")
        rest = {(item["where"], item["names"][0]) for item in tidy.prepare(self.root)["rest"]}
        self.assertEqual(rest, {("Northstar_2024_Harbor", "loose.mov"), ("Northstar_2024_Harbor/stuff", "b.mov"),
                                ("", "Northstar_2025_Audio")})

    def test_names_people_wrote_keep_their_words(self):
        name = lambda own, kinds, *above: tidy.full_name("Northstar_2024_Baycity", [*above, own], kinds)  # noqa: E731
        top = "Northstar_2024_Baycity"
        self.assertEqual(name("Rivera Northstar DAY 1 Card 1", {"card"}), f"{top}_Video_RawFootage_Rivera_Day1_Card_1")
        self.assertEqual(name("Rivera Day two Card four", {"video"}, "Day2", "Raw Footage"),
                         f"{top}_Video_RawFootage_Day2_Rivera_Card_Four")
        self.assertEqual(name("Baycity Interviews", {"video"}), f"{top}_Video_Baycity_Interviews")
        self.assertEqual(name("Northstar 2024 Baycity Interviews", {"video"}), f"{top}_Video_Interviews")
        self.assertEqual(tidy.full_name("Harbor_Gala_2024", ["Harbor walk"], {"photo"}), "Harbor_Gala_2024_Photos_Harbor_Walk")
        self.assertTrue(name("word " * 60, {"photo"}).startswith(f"{top}_Photos_Word"))
        self.assertLessEqual(len(name("word " * 60, {"photo"})), 120)

    def test_long_names_stay_apart(self):
        names = {tidy.full_name("Northstar_2024_Baycity", ["word" * 19, "more" * 19, f"Day {day}"], {"video"}) for day in (1, 2)}
        self.assertEqual(len(names), 2)
        self.assertTrue(all(len(name) <= 120 for name in names))

    def test_a_card_and_a_noted_folder_in_the_chosen_event(self):
        self.root = self.root.rename(self.root.parent / "Northstar_2025_Baycity")
        self.make("Cam A/DCIM/100CANON/C1.MOV", "Interviews/a.wav", "Interviews/Interviews_README.txt")
        top = "Northstar_2025_Baycity"
        self.assertEqual(self.places(f"{top}: 1, 2"), {"Cam A": f"{top}_Video_RawFootage_Cam_A",
                                                       "Interviews": f"{top}_Audio_Interviews"})

    def test_photo_cards_are_raw_photos_whatever_the_answer_says(self):
        self.make("Card 1/DCIM/100CANON/_A1.CR3", "Card 1/DCIM/100CANON/._C1.MP4", "Card 2/DCIM/100CANON/_A1.CR3", "Card 2/notes.pdf",
                  "Card 3/DCIM/100CANON/_A1.CR3", "Card 3/DCIM/101CANON/C1.MP4", "Card 4/PRIVATE/M4ROOT/P1.JPG")
        self.make(*(f"Card 5/DCIM/100CANON/P{n}.JPG" for n in range(5200)), "Card 5/DCIM/999CANON/C1.MP4")
        items = {"/".join([item["where"], *item["names"][:1]]).strip("/"): item for item in tidy.look(self.root)["items"]}
        self.assertEqual({name: item["only_photos"] for name, item in items.items() if item["why"]},
                         {"Card 1": True, "Card 2/DCIM": True, "Card 3": False, "Card 4": True, "Card 5": False})
        top = "Northstar_2025_Baycity"
        for below, name in (([], "Card_1"), (["Photos"], "Card_1"), (["Day 1"], "Day1_Card_1"), (["Raw Photos"], "Card_1")):
            self.assertEqual(tidy.full_name(top, [*below, "Card 1"], {"photo card"}), f"{top}_Photos_Raw_{name}")
        self.assertEqual(tidy.full_name(top, ["Video", "Raw Footage", "Card 1"], {"photo card"}), f"{top}_Photos_Raw_Card_1")
        for below in (["Raw Photos"], ["Photos", "Raw"], [f"{top}_Photos_Raw"]):
            self.assertEqual(tidy.full_name(top, below, {"photo", "photo card"}), f"{top}_Photos_Raw")

    def test_a_private_file_in_something_like_a_card_is_noticed(self):
        self.make("Records/101_HR/payroll.pdf")
        self.assertTrue(tidy.look(self.root)["items"][0]["holds_private"])

    def test_a_shortcut_by_another_name_for_the_same_place_counts(self):
        self.make("Clips/a.mov")
        other = self.root.parent / "other name"
        other.symlink_to(self.root)
        os.symlink(other / "Clips/a.mov", self.root / "talk")
        self.assertIn("Clips/a.mov", tidy.shortcuts(self.root))

    def test_event_places_that_need_care(self):
        self.make("agenda.pdf", "Cam A/DCIM/100CANON/C1.MOV", "DCIM/100CANON/C2.MOV", "Northstar_2025_Baycity/n1.jpg",
                  "Northstar_2025_Baycity/n2.jpg", "Edit/film.prproj", "talk.mov")
        top, year = "Northstar_2025_Baycity", "Projects_2025"
        at = self.places(f"{top}: 1, 3, 4, 6\n{top}/Edit: 5\n{year}/{top}/Interviews: 2")
        self.assertEqual(at, {
            "agenda.pdf": top, "Cam A": f"{top}/{top}_Video_RawFootage_Cam_A", "DCIM": f"{top}/{top}_Video_RawFootage_DCIM",
            top: top, "Edit": f"{top}/Edit", "talk.mov": f"{year}/{top}/{top}_Video_Interviews"})

    def test_an_ordinary_folder_in_an_event_gets_the_full_name(self):
        self.make("Northstar 2024 Harbor photos/NS_001.jpg", "Northstar 2024 Harbor photos/NS_002.jpg", "recap.mov")
        top = "Northstar_2024_Harbor"
        for answer in (f"{top}: 1, 2", f"{top}/Photos: 2\n{top}: 1"):
            self.assertEqual(self.places(answer)["Northstar 2024 Harbor photos"], f"{top}/{top}_Photos")
            tidy.SAVED.unlink(missing_ok=True)

    def test_an_event_folder_with_its_old_name_does_not_block_what_joins_it(self):
        self.make("Northstar 2024 Harbor/NS_001.jpg", "Northstar 2024 Harbor/NS_002.jpg", "notes.pdf")
        top = "Northstar_2024_Harbor"
        at = self.places(f"{top}: 1, 2")
        self.assertEqual((at["notes.pdf"], at["Northstar 2024 Harbor"]), (top, f"{top}/{top}_Photos"))
        (self.root / "notes.pdf").unlink()
        self.assertEqual(self.places(f"{top}: 1"), {"Northstar 2024 Harbor": top})

    def test_a_folder_name_cannot_climb_out(self):
        self.assertEqual(tidy.clean_folder("../../etc/./x\x1b[31m"), "etc/x[31m")
        self.assertEqual(tidy.clean_folder("a/b/c/d/e"), "a/b/c")
        self.assertEqual(tidy.clean_folder("/.."), "")

    def test_a_file_name_cannot_add_lines_to_the_request(self):
        self.make("a\nTrash: 1-9.pdf")
        self.assertEqual(len(tidy.listing(tidy.look(self.root)["items"]).splitlines()), 2)

    def test_a_year_nobody_wrote_is_pointed_out(self):
        self.make("northstar talk.mov", "harbor 25 talk.mov")
        result = plan(self.root, ask=lambda text: ("Harbor_2025: 1\nNorthstar_2024: 2", 1, 1))
        self.assertEqual(result["years"], ["Northstar_2024"])

    def test_same_names_do_not_meet(self):
        self.make("one/plan.pdf", "one/x.mov", "two/plan.pdf", "two/y.mov")
        result = plan(self.root, ask=lambda text: ("All: 1-4", 1, 1))
        self.assertEqual(tidy.clashes(result["items"]), [])
        self.assertEqual({item["folder_to"] for item in result["items"]}, {"All/one", "All/two"})

    def test_a_kept_folder_is_not_put_inside_its_own_name(self):
        item = {"folder": True, "names": ["cottage 2023"]}
        self.assertEqual(tidy.target("Photos/Cottage_2023", item), "Photos/cottage 2023")
        self.assertEqual(tidy.target("Photos", item), "Photos/cottage 2023")

    def test_long_lists_are_asked_in_parts_that_know_the_folders(self):
        self.make("apple plan.pdf", "berry plan.pdf", "cherry plan.pdf")
        asked = []
        with mock.patch.object(tidy, "AT_ONCE", 2):
            plan(self.root, ask=lambda text: (asked.append(text), ("Fruit: 1-2", 1, 1))[1])
        self.assertEqual(len(asked), 2)
        self.assertIn("Fruit", asked[1])

    def test_the_key_stays_out_of_messages_and_redirects(self):
        import io
        import urllib.error
        error = urllib.error.HTTPError(tidy.ADDRESS, 403, "SECRET", {}, io.BytesIO(b"SECRET"))
        opener = mock.Mock()
        opener.open.side_effect = error
        with mock.patch.dict(os.environ, {"AWS_BEARER_TOKEN_BEDROCK": "SECRET"}), \
                mock.patch("urllib.request.build_opener", return_value=opener):
            with self.assertRaises(tidy.Trouble) as caught:
                tidy.ask_ergo("x")
        self.assertNotIn("SECRET", str(caught.exception))
        self.assertIsNone(tidy.NoRedirects().redirect_request(None, None, 302, "", {}, "https://example.com"))

    def test_an_answer_cut_short_is_not_used(self):
        import io
        reply = {"output": {"message": {"content": [{"text": "A: 1"}]}}, "usage": {"inputTokens": 1, "outputTokens": 1},
                 "stopReason": "max_tokens"}
        opener = mock.Mock()
        opener.open.return_value = io.BytesIO(json.dumps(reply).encode())
        with mock.patch.dict(os.environ, {"AWS_BEARER_TOKEN_BEDROCK": "x"}), \
                mock.patch("urllib.request.build_opener", return_value=opener):
            with self.assertRaises(tidy.Trouble):
                tidy.ask_ergo("x")


if __name__ == "__main__":
    unittest.main()
