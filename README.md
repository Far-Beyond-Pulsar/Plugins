# Pulsar plugins and packages

## List a package

Add `packages/<id>.json` in a pull request. It says only where the package is:

```json
{ "id": "acme.rocks", "repo_url": "https://github.com/acme/rocks", "folder": "rocks" }
```

Leave `folder` out when the package is at the root of its repository. The repository is public and
has releases: tags like `v1.0.0`, or `acme.rocks-v1.0.0` when it releases several packages.

Everything else is read from the newest release, so a new release shows up without editing the
list. The [workflow](.github/workflows/package-index.yml) writes it to `index.json`, which the
editor downloads. Do not edit that file.

| Shown | Read from |
|---|---|
| Name, sentence | `pulsar-package.toml`, else `pulsar-plugin.toml` |
| Icon (PNG, JPEG or WebP, at most 32 KB) | `icon` in `pulsar-plugin.toml` |
| Publisher | The owner of the repository |
| License, links | `pulsar-package.toml`, `pulsar-plugin.toml`, `Cargo.toml` |
| Newest version and its date | The release tag |
| Oldest version of Pulsar | `engine` in `pulsar-package.toml` |
| Code or content only | `plugins` in `pulsar-package.toml` |
| Categories | `categories` in `pulsar-package.toml`: `languages`, `rendering`, `gameplay`, `assets`, `editor-tools` |
| File types | `[contributes] extensions` in `pulsar-plugin.toml` |

The workflow only reads files. It never clones, builds or runs a package. Being listed does not
mean that anyone reviewed a package.

## Deprecate or withdraw

Two more keys can be added to a listing:

- `"replaced_by": "other.id"` says to use that package instead. It stays installed where it is used.
- `"withdrawn": ["1.2.0"]` takes a release back. It is not offered to projects that do not have it,
  and a project with it in `Pulsar.lock` still restores it.

## `plugins/`

The Pulsar Hub reads this folder. It is separate from the list above.
