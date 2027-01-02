"""Run with `python3 -m unittest discover -s scripts`."""

import unittest

import index


class FakeGitHub:
    def __init__(self, tags, files, down=False):
        self._tags, self._files, self.down = tags, files, down

    def tags(self, repo):
        if self.down:
            raise index.Unreachable("down")
        return self._tags

    def date(self, repo, commit):
        return "2027-01-31"

    def file(self, repo, commit, path, most):
        return self._files.get((commit, path))


ENTRY = index.entry_of(b'{"id": "acme.rocks", "repo_url": "https://github.com/acme/rocks", "folder": "rocks"}')


def release(version):
    manifest = f'id = "acme.rocks"\nname = "Rocks"\nversion = "{version}"\nplugins = ["code"]\nengine = "0.9.0"\n'
    return manifest.encode()


class IndexTest(unittest.TestCase):
    def github(self, **more):
        files = {
            ("b", "rocks/pulsar-package.toml"): release("1.4.0"),
            ("b", "rocks/code/pulsar-plugin.toml"): b'description = "Grey"\n[contributes]\nextensions = [".Rock"]\n',
            ("b", "rocks/code/Cargo.toml"): b'[package]\nlicense = "MIT"\nrepository = "https://github.com/acme/rocks"\n',
            ("a", "rocks/pulsar-package.toml"): release("1.3.0"),
        }
        return FakeGitHub([("v1.3.0", "a"), ("v1.4.0", "b"), ("v2.0.0-rc.1", "c"), ("other-v9.0.0", "d")], files, **more)

    def test_a_new_release_shows_without_editing_the_list(self):
        listing = index.listing_of(self.github(), ENTRY)
        self.assertEqual(listing["version"], "1.4.0")
        self.assertEqual(listing["author"], "acme")
        self.assertEqual(listing["description"], "Grey")
        self.assertEqual(listing["license"], "MIT")
        self.assertEqual(listing["contributes"], {"extensions": ["rock"]})
        self.assertEqual(listing["links"]["issues"], "https://github.com/acme/rocks/issues")
        self.assertTrue(listing["has_code"])

    def test_a_withdrawn_version_is_not_the_newest(self):
        listing = index.listing_of(self.github(), dict(ENTRY, withdrawn=["1.4.0"]))
        self.assertEqual((listing["version"], listing["withdrawn"]), ("1.3.0", ["1.4.0"]))

    def test_own_tags_come_before_plain_ones(self):
        tags = [("v5.0.0", "a"), ("acme.rocks-v1.0.0", "b")]
        self.assertEqual(index.newest(tags, "acme.rocks", set()), ("1.0.0", "b"))

    def test_what_cannot_be_read_now_is_kept(self):
        index_, problems = index.index_of(self.github(down=True), [ENTRY], {"acme.rocks": {"id": "acme.rocks"}})
        self.assertEqual(index_, {"packages": [{"id": "acme.rocks"}]})
        self.assertEqual(len(problems), 1)

    def test_a_withdrawal_stays_listed_when_no_release_is_left(self):
        entry = dict(ENTRY, withdrawn=["1.4.0", "1.3.0"])
        found, problems = index.index_of(self.github(), [entry], {})
        self.assertEqual(found["packages"][0]["withdrawn"], ["1.4.0", "1.3.0"])
        self.assertEqual(len(problems), 1)

    def test_odd_files_of_one_package_do_not_stop_the_index(self):
        github = self.github()
        github._files[("b", "rocks/code/Cargo.toml")] = b"package = 1"
        found, problems = index.index_of(github, [ENTRY], {})
        self.assertEqual(found, {"packages": []})
        self.assertEqual(len(problems), 1)

    def test_a_person_writes_only_where_it_is(self):
        for data in [
            b'{"id": "a.b", "repo_url": "https://elsewhere.invalid/a/b"}',
            b'{"id": "a.b", "repo_url": "a/b", "folder": "../up"}',
            b'{"id": "a.b", "repo_url": "a/b", "name": "typed by hand"}',
            b'{"id": "a.b", "repo_url": "a/b", "replaced_by": "a.b"}',
        ]:
            with self.assertRaises(index.Invalid):
                index.entry_of(data)


if __name__ == "__main__":
    unittest.main()
