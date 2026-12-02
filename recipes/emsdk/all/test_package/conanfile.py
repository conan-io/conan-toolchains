import os
from io import StringIO

from conan import ConanFile
from conan.errors import ConanException
from conan.tools.build import can_run


class TestPackageConan(ConanFile):
    settings = "os", "arch", "compiler", "build_type"

    def requirements(self):
        self.requires(self.tested_reference_str)

    def _check_version(self, command, expected):
        # The tools found in the PATH must be the ones of the package, not other installed ones
        output = StringIO()
        self.run(command, env="conanrun", stdout=output)
        first_line = output.getvalue().strip().splitlines()[0]
        if expected not in first_line:
            raise ConanException(f"'{command}' should print version {expected}, got: {first_line}")

    def test(self):
        # Check the package provides working binaries
        if can_run(self):
            emsdk = self.dependencies[self.tested_reference_str]
            version = str(emsdk.ref.version)
            self._check_version("emcc --version", f" {version} ")
            self._check_version("em++ --version", f" {version} ")

            # bin/node/<node version>_64bit
            node_folders = os.listdir(os.path.join(emsdk.package_folder, "bin", "node"))
            node_version = node_folders[0].split("_")[0]
            self._check_version("node -v", f"v{node_version}")
