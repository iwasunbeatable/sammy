from pythonforandroid.recipe import PyProjectRecipe


class PycryptodomexRecipe(PyProjectRecipe):
    version = "3.24.2"
    url = "https://files.pythonhosted.org/packages/f3/c2/f5855412372e47d635599a97c00cfcf9fc40accac9436a11bf9ded19f859/pycryptodomex-{version}.tar.gz"
    sha256 = "e4dbc29e2575365d15e272f769329106277649aea081e2119cf43d66950f8f8f"
    depends = ["cffi"]

    def get_recipe_env(self, arch, **kwargs):
        env = super().get_recipe_env(arch, **kwargs)
        env["CFLAGS"] = env.get("CFLAGS", "") + " -Wno-error"
        return env


recipe = PycryptodomexRecipe()
