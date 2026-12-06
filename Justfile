build:
    flatpak-builder --user --force-clean --install-deps-from=flathub --disable-rofiles-fuse --repo=repo builddir com.t3tools.t3code.yml

build-bundle:
    flatpak build-bundle repo t3code.flatpak com.t3tools.t3code master --runtime-repo=https://flathub.org/repo/flathub.flatpakrepo

check:
    bash tests/check-publication.sh source

test: check
