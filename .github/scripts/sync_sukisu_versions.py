"""每日同步 SukiSU Nova 管理器。

读取 SukiSU Nova 最新正式发布，核对管理器的 UAPI / 扩展接口与
Build_SukiSU_Nova.yml 固定的内核源码（SUKISU_SETUP_REF）一致后，
把管理器 tag 和 versionCode 写进该工作流的 NOVA_MANAGER_* 两行。
接口不一致时报错退出，不改文件；固定源码不会被自动更换。
"""

import argparse
import base64
import json
import os
import re
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen


NOVA_API = "https://api.github.com/repos/SukiSU-Nova/SukiSU-Nova/"
NOVA_WORKFLOW = Path(__file__).resolve().parents[1] / "workflows" / "Build_SukiSU_Nova.yml"
NOVA_BRANCH = "builtin"
NOVA_ABI = "arm64-v8a"
NOVA_APK = re.compile(r"^SukiSU_Nova_(v[0-9][^_]*)_([0-9]{5,})-([A-Za-z0-9_]+(?:-[A-Za-z0-9_]+)*)-release\.apk$")
MANAGER_HEADERS = {"uapi": ("uapi/supercall.h",), "extension": ("uapi/extension.h",)}
KERNEL_HEADERS = {
    "uapi": ("kernel/include/uapi/supercall.h", "uapi/supercall.h"),
    "extension": ("kernel/include/uapi/extension.h", "uapi/extension.h"),
}
MANAGER_LINES = re.compile(r'(?m)^  NOVA_MANAGER_TAG: "[^"\n]*"\n  NOVA_MANAGER_VERSION: "[^"\n]*"$')


def release_version(release):
    """旧版 Ultra 管理器的 versionCode 解析，verify_sukisu_uapi.py 仍在用；Nova 发布一律拒绝。"""
    if release.get("draft") or release.get("prerelease"):
        raise ValueError("Expected an official stable release")
    if not release.get("tag_name"):
        raise ValueError("Release has no tag_name")
    names = [asset.get("name", "") for asset in release.get("assets", [])]
    if any(name.startswith("SukiSU_Nova_") for name in names):
        raise ValueError("Nova Manager releases cannot update the legacy Ultra version contract")
    apks = [name for name in names if re.search(r"\.apk$", name, re.I)]
    preferred = [name for name in apks if re.match(r"^SukiSU_", name, re.I)]
    apks = preferred or apks
    for name in apks:
        match = re.search(r"[_-]([0-9]{5,})-release\.apk$", name)
        if match and int(match[1]) > 0:
            return match[1]
    for name in apks:
        matches = re.findall(r"[0-9]{5,}", name)
        if matches and int(matches[-1]) > 0:
            return matches[-1]
    raise ValueError("No Manager APK versionCode found in official release assets")


def nova_release(release):
    """返回 (tag, versionCode)，要求是带 arm64-v8a 管理器 APK 的正式发布。"""
    if release.get("draft") or release.get("prerelease"):
        raise ValueError("最新发布不是正式版（draft/prerelease）")
    tag = release.get("tag_name") or ""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", tag):
        raise ValueError(f"发布的 tag_name 无效：{tag!r}")
    apks = {}
    for asset in release.get("assets", []):
        match = NOVA_APK.match(asset.get("name", ""))
        if match:
            apks[match[3]] = match[2]
    if NOVA_ABI not in apks:
        raise ValueError(f"发布 {tag} 里没有 {NOVA_ABI} 的 SukiSU Nova 管理器 APK")
    if len(set(apks.values())) != 1:
        raise ValueError(f"发布 {tag} 各架构 APK 的 versionCode 不一致：{apks}")
    version = apks[NOVA_ABI]
    if int(version) <= 0:
        raise ValueError(f"发布 {tag} 的 versionCode 无效：{version}")
    return tag, version


def workflow_pin(source):
    """读取 Nova 工作流固定的内核源码提交，并要求表单两处默认值与 SUKISU_SETUP_REF 一致。"""
    normalized = source.replace("\r\n", "\n")
    setup = re.findall(r'(?m)^  SUKISU_SETUP_REF: "([0-9a-f]{40})"$', normalized)
    if len(setup) != 1:
        raise ValueError("Nova 工作流里应当恰好有一个 40 位的 SUKISU_SETUP_REF")
    defaults = re.findall(
        r'(?m)^      sukisu_ref:\n(?:        (?!default:)[^\n]*\n)*        default: "([^"\n]*)"$',
        normalized,
    )
    if len(defaults) != 2 or set(defaults) != {setup[0]}:
        raise ValueError(f"sukisu_ref 默认值 {defaults} 与 SUKISU_SETUP_REF {setup[0]} 不一致")
    return setup[0]


def update_manager(source, tag, version):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", tag):
        raise ValueError("Invalid Manager tag")
    if not re.fullmatch(r"[0-9]{5,}", version) or int(version) <= 0:
        raise ValueError("Invalid versionCode")
    newline = "\r\n" if "\r\n" in source else "\n"
    normalized = source.replace("\r\n", "\n")
    block = f'  NOVA_MANAGER_TAG: "{tag}"\n  NOVA_MANAGER_VERSION: "{version}"'
    updated, count = MANAGER_LINES.subn(lambda _: block, normalized)
    if count != 1:
        raise ValueError("Nova 工作流里找不到唯一的 NOVA_MANAGER_TAG / NOVA_MANAGER_VERSION 两行，文件未改动")
    return updated.replace("\n", newline)


def github_json(path):
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "op13-sukisu-nova-sync",
    }
    if token := os.environ.get("GH_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    with urlopen(Request(NOVA_API + path, headers=headers), timeout=30) as response:
        return json.load(response)


def latest_release():
    return github_json("releases/latest")


def upstream_file(paths, ref, optional=False):
    """按顺序取第一个存在的文件；全都 404 时，optional 返回空串，否则报错。"""
    for path in paths:
        try:
            payload = github_json(f"contents/{path}?ref={quote(ref, safe='')}")
        except HTTPError as error:
            if error.code == 404:
                continue
            raise
        return base64.b64decode(payload["content"]).decode("utf-8-sig")
    if optional:
        return ""
    raise ValueError(f"上游 {ref} 中没有 {' / '.join(paths)}")


def check_pair(tag, kernel_ref, fetch=upstream_file):
    """核对管理器 tag 与内核提交的接口；不兼容时报错。"""
    from verify_sukisu_uapi import extension_contract, parse_uapi_version

    manager_uapi = parse_uapi_version(fetch(MANAGER_HEADERS["uapi"], tag))
    kernel_uapi = parse_uapi_version(fetch(KERNEL_HEADERS["uapi"], kernel_ref))
    if manager_uapi != kernel_uapi:
        raise ValueError(
            f"Nova 管理器 {tag} 是 UAPI {manager_uapi}，固定内核 {kernel_ref[:7]} 是 UAPI {kernel_uapi}。"
            "需要换一组新的 sukisu_ref / susfs_ref 配对并完整构建验证，工作流未改动。"
        )
    manager_ext = extension_contract(fetch(MANAGER_HEADERS["extension"], tag, optional=True))
    kernel_ext = extension_contract(fetch(KERNEL_HEADERS["extension"], kernel_ref, optional=True))
    if manager_ext["version_spoof"] and not kernel_ext["version_spoof"]:
        raise ValueError(
            f"Nova 管理器 {tag} 需要版本伪装扩展，固定内核 {kernel_ref[:7]} 没有。工作流未改动。"
        )
    return {
        "manager_uapi": manager_uapi,
        "kernel_uapi": kernel_uapi,
        "manager_extension_api": manager_ext["api"],
        "kernel_extension_api": kernel_ext["api"],
    }


def builtin_drift(kernel_ref):
    """返回 (builtin 分支最新提交, 比固定提交多出的提交数)。"""
    head = github_json(f"branches/{NOVA_BRANCH}")["commit"]["sha"]
    if head == kernel_ref:
        return head, 0
    return head, int(github_json(f"compare/{kernel_ref}...{head}")["ahead_by"])


def sync_workflow(path, release, check=False, fetch=upstream_file):
    tag, version = nova_release(release)
    original = path.read_bytes().decode("utf-8")
    kernel_ref = workflow_pin(original)
    pair = check_pair(tag, kernel_ref, fetch)
    updated = update_manager(original, tag, version)
    changed = original != updated
    if changed and not check:
        path.write_bytes(updated.encode("utf-8"))
    return {"tag": tag, "version": version, "kernel_ref": kernel_ref, "changed": changed, **pair}


def summary_lines(result, drift):
    lines = [
        f"- 最新 Nova 管理器：{result['tag']}（versionCode {result['version']}）",
        f"- 接口核对：管理器 UAPI {result['manager_uapi']} = 固定内核 `{result['kernel_ref'][:7]}` UAPI {result['kernel_uapi']}；"
        f"扩展 API {result['manager_extension_api']} / {result['kernel_extension_api']}",
    ]
    head, ahead = drift
    if head is None:
        lines.append(f"- {NOVA_BRANCH} 分支：查询失败，未比较")
    elif ahead:
        lines.append(
            f"- {NOVA_BRANCH} 分支已前进到 `{head[:7]}`（多 {ahead} 个提交）；固定源码不会自动更换，需人工验证后更新"
        )
    else:
        lines.append(f"- {NOVA_BRANCH} 分支与固定源码一致")
    return lines


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    try:
        result = sync_workflow(NOVA_WORKFLOW, latest_release(), args.check)
    except (OSError, ValueError, KeyError) as error:
        print(f"Nova sync failed: {error}", file=sys.stderr)
        return 1
    try:
        drift = builtin_drift(result["kernel_ref"])
    except (OSError, ValueError, KeyError) as error:
        print(f"::warning::{NOVA_BRANCH} 分支比较失败：{error}")
        drift = (None, 0)
    if drift[1]:
        print(f"::notice::SukiSU Nova {NOVA_BRANCH} 分支比固定源码多 {drift[1]} 个提交（最新 {drift[0][:7]}）")
    lines = summary_lines(result, drift)
    print("\n".join(lines))
    print("Workflow needs an update" if args.check and result["changed"] else
          "Workflow updated" if result["changed"] else "Workflow already current")
    if not args.check:
        if output := os.environ.get("GITHUB_OUTPUT"):
            with open(output, "a", encoding="utf-8") as stream:
                stream.write(
                    f"tag={result['tag']}\nversion={result['version']}\n"
                    f"changed={str(result['changed']).lower()}\n"
                )
        if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(summary, "a", encoding="utf-8") as stream:
                stream.write("\n".join(["## SukiSU Nova 管理器同步", *lines, ""]) + "\n")
    return int(args.check and result["changed"])


if __name__ == "__main__":
    sys.exit(main())
