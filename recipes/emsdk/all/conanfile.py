import os
from pathlib import Path

from conan import ConanFile
from conan.tools.env import Environment, VirtualBuildEnv
from conan.tools.files import chdir, copy, download, get, save, unzip
from conan.tools.layout import basic_layout
from conan.tools.scm import Version

required_conan_version = ">=2.1"


class EmSDKConan(ConanFile):
    name = "emsdk"
    description = "Emscripten SDK. Emscripten is an Open Source LLVM to JavaScript compiler"
    url = "https://github.com/conan-io/conan-center-index"
    homepage = "https://github.com/kripken/emscripten"
    topics = ("emsdk", "emscripten", "sdk", "emcc", "em++", "nodejs")
    license = "MIT"
    package_type = "application"
    settings = "os", "arch"

    def layout(self):
        basic_layout(self, src_folder="src")

    def source(self):
        get(self, **self.conan_data["sources"][self.version], destination=self.source_folder, strip_root=True)
        for name, port in self._ports.items():
            download(
                self,
                port["url"],
                os.path.join(self.source_folder, self._ports_archives, f"{name}.zip"),
                sha256=port["sha256"],
            )

    @property
    def _emscripten(self):
        return os.path.join(self.package_folder, "bin", "upstream", "emscripten")

    @property
    def _em_config(self):
        # Written by `emsdk activate` in the emsdk root
        return os.path.join(self.package_folder, "bin", ".emscripten")

    @property
    def _em_cache(self):
        # Emscripten's default cache since 1.39.16, the one finalize() fills
        return os.path.join(self._emscripten, "cache")

    @property
    def _ports(self):
        return self.conan_data.get("ports", {}).get(self.version, {})

    @property
    def _ports_archives(self):
        return ".emscripten_ports"

    @property
    def _node_path(self):
        subfolders = [path for path in (Path(self.package_folder) / "bin" / "node").iterdir() if path.is_dir()]
        if len(subfolders) != 1:
            return None
        node_folder = os.path.join("bin", "node", subfolders[0].name)
        bin_folder = os.path.join(node_folder, "bin")
        # emsdk's node archives have the executables in a bin folder, except the official Windows
        # archive (node >= 24 on Windows) which has them at its root
        return bin_folder if os.path.isdir(os.path.join(self.package_folder, bin_folder)) else node_folder

    def generate(self):
        # To avoid issues when cross-compiling or with not common arch in profiles we need to set EMSDK_ARCH
        # This is important for the emsdk install command
        env = VirtualBuildEnv(self)
        # Special consideration for armv8 as emsdk expects "arm64"
        arch = "arm64" if str(self.settings.arch) == "armv8" else str(self.settings.arch)
        env.environment().define("EMSDK_ARCH", arch)
        env.generate()

    def build(self):
        with chdir(self, self.source_folder):
            emsdk = "emsdk.bat" if self.settings_build.os == "Windows" else "./emsdk"
            self.run(f"{emsdk} install latest")
            self.run(f"{emsdk} activate latest")

    def package(self):
        copy(self, "LICENSE", src=self.source_folder, dst=os.path.join(self.package_folder, "licenses"))
        copy(self, "*", src=self.source_folder, dst=os.path.join(self.package_folder, "bin"))

    def finalize(self):
        copy(self, "*", src=self.immutable_package_folder, dst=self.package_folder)
        embuilder = self._define_tool_var("embuilder", self.info.settings.os)
        # Unpack the ports where emscripten looks for them, marked with their URL, so that
        # `embuilder` finds them up to date instead of downloading them with python's urllib
        ports_folder = os.path.join(self._em_cache, "ports")
        for name, port in self._ports.items():
            port_folder = os.path.join(ports_folder, name)
            unzip(self, os.path.join(self.package_folder, "bin", self._ports_archives, f"{name}.zip"), port_folder)
            save(self, os.path.join(port_folder, ".emscripten_url"), port["url"] + "\n")
        # Use this package's config, cache and python whatever the caller's environment: the EM_CONFIG of
        # another emsdk (e.g. from its conanbuild env) would select that emsdk's LLVM and node. And env=None,
        # as without a generators folder (packages downloaded or already built) conan would source the
        # conanbuild env of the current folder, overriding these
        env = Environment()
        env.define_path("EM_CONFIG", self._em_config)
        env.define_path("EM_CACHE", self._em_cache)
        python = self._python(self.info.settings.os)
        if python:
            env.define_path("EMSDK_PYTHON", python)
        with env.vars(self).apply():
            self.run(f"{embuilder} build MINIMAL", env=None)

    def _define_tool_var(self, value, os_name=None):
        # Emscripten >= 6 ships native .exe launchers on Windows, .bat files were removed
        suffix = ""
        if (os_name or self.settings.os) == "Windows":
            suffix = ".exe" if Version(self.version) >= "6" else ".bat"
        return os.path.join(self._emscripten, f"{value}{suffix}")

    def _python(self, os_name=None):
        # emsdk bundles python on Windows and macOS (not on Linux) in bin/python/<version>_64bit, and its
        # emsdk_env points EMSDK_PYTHON to it: the emcc launchers use it before the python in the PATH
        # (emscripten requires python >= 3.10, while /usr/bin/python3 is 3.9 on macOS)
        python_folder = Path(self.package_folder) / "bin" / "python"
        subfolders = [path for path in python_folder.iterdir() if path.is_dir()] if python_folder.is_dir() else []
        if len(subfolders) != 1:
            return None
        if (os_name or self.settings.os) == "Windows":
            return str(subfolders[0] / "python.exe")
        return str(subfolders[0] / "bin" / "python3")

    def package_info(self):
        self.cpp_info.bindirs = ["bin", os.path.join("bin", "upstream", "emscripten"), self._node_path]
        self.cpp_info.includedirs = []
        self.cpp_info.libdirs = []
        self.cpp_info.resdirs = []

        # The emscripten tools are in the PATH of both contexts, so they need their python in both of them
        python = self._python()
        if python:
            self.buildenv_info.define_path("EMSDK_PYTHON", python)
            self.runenv_info.define_path("EMSDK_PYTHON", python)

        # If we are not building for Emscripten, probably we don't want to inject following environment variables,
        #   but it might be legit use cases... until we find them, let's be conservative.
        if not hasattr(self, "settings_target") or self.settings_target is None:
            return

        if self.settings_target.os != "Emscripten":
            self.output.warning(
                f"You've added {self.name}/{self.version} as a build requirement, while os={self.settings_target.os} != Emscripten"
            )
            return

        toolchain = os.path.join(
            self.package_folder, "bin", "upstream", "emscripten", "cmake", "Modules", "Platform", "Emscripten.cmake"
        )
        self.conf_info.prepend("tools.cmake.cmaketoolchain:user_toolchain", toolchain)

        self.buildenv_info.define_path("EMSDK", os.path.join(self.package_folder, "bin"))
        self.buildenv_info.define_path("EMSCRIPTEN", self._emscripten)
        self.buildenv_info.define_path("EM_CONFIG", self._em_config)
        self.buildenv_info.define_path("EM_CACHE", self._em_cache)

        compiler_executables = {
            "c": self._define_tool_var("emcc"),
            "cpp": self._define_tool_var("em++"),
        }
        self.conf_info.update("tools.build:compiler_executables", compiler_executables)
        self.buildenv_info.define_path("CC", compiler_executables["c"])
        self.buildenv_info.define_path("CXX", compiler_executables["cpp"])
        self.buildenv_info.define_path("AR", self._define_tool_var("emar"))
        self.buildenv_info.define_path("NM", self._define_tool_var("emnm"))
        self.buildenv_info.define_path("RANLIB", self._define_tool_var("emranlib"))
        self.buildenv_info.define_path("STRIP", self._define_tool_var("emstrip"))
