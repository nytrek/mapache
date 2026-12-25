# Linux build and install. On Windows use mapache.exe or Mapache.bat.
PREFIX ?= /usr/local
PYTHON ?= /usr/bin/python3
CRATE = scanner/linux
BUNDLED = mapache/linux/bin/mapache-scan
BUILT = $(CRATE)/target/release/mapache-scan
# The release archive already brings the scanner.
SCANNER = $(or $(wildcard $(BUNDLED)),$(BUILT))
LIB = $(PREFIX)/lib/mapache
DEST = $(DESTDIR)$(LIB)/mapache

.PHONY: build install uninstall check

build: $(SCANNER)

$(BUILT): $(CRATE)/Cargo.toml $(CRATE)/Cargo.lock $(wildcard $(CRATE)/src/*.rs)
	cargo build --release --locked --manifest-path $(CRATE)/Cargo.toml
	@touch $@

# Does not build: run `make` first, without sudo.
install:
	@test -x $(SCANNER) || { echo "Run make first (without sudo)"; exit 1; }
	rm -rf "$(DESTDIR)$(LIB)"
	cd mapache && find . -path ./windows -prune -o \( -name '*.py' -o -name '*.json' \) -exec install -Dm644 {} "$(DEST)/{}" \;
	install -Dm755 $(SCANNER) "$(DEST)/linux/bin/mapache-scan"
	install -d "$(DESTDIR)$(PREFIX)/bin"
	printf '#!/bin/sh\nexec %s -I -c "import sys; sys.path.append('"'%s'"'); from mapache.app import main; main()" "$$@"\n' \
		"$(PYTHON)" "$(LIB)" > "$(DESTDIR)$(PREFIX)/bin/mapache"
	chmod 755 "$(DESTDIR)$(PREFIX)/bin/mapache"

uninstall:
	rm -rf "$(DESTDIR)$(LIB)" "$(DESTDIR)$(PREFIX)/bin/mapache"

check: build
	cargo test --locked --manifest-path $(CRATE)/Cargo.toml
	cargo clippy --locked --manifest-path $(CRATE)/Cargo.toml --all-targets -- -D warnings
	$(PYTHON) -m unittest discover -s tests/linux
