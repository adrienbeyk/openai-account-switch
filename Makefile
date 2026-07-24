APP_NAME    = OpenAI Account Switch
BUNDLE      = dist/$(APP_NAME).app
PREFIX     ?= /usr/local

.PHONY: build clean install install-cli uninstall

build:
	mkdir -p "$(BUNDLE)/Contents/MacOS" "$(BUNDLE)/Contents/Resources"
	swiftc -O -o "$(BUNDLE)/Contents/MacOS/$(APP_NAME)" app/main.swift
	cp app/Info.plist "$(BUNDLE)/Contents/Info.plist"
	cp bin/codex-account-switch "$(BUNDLE)/Contents/Resources/codex-account-switch"
	chmod +x "$(BUNDLE)/Contents/Resources/codex-account-switch"
	codesign --force --deep -s - "$(BUNDLE)"
	@echo "Built $(BUNDLE)"

install: build
	rm -rf "/Applications/$(APP_NAME).app"
	cp -R "$(BUNDLE)" "/Applications/$(APP_NAME).app"
	@echo "Installed to /Applications. Launch it from Spotlight or:"
	@echo "  open -a \"$(APP_NAME)\""

install-cli:
	install -m 0755 bin/codex-account-switch "$(PREFIX)/bin/codex-account-switch"
	@echo "Installed $(PREFIX)/bin/codex-account-switch"

uninstall:
	rm -rf "/Applications/$(APP_NAME).app"
	rm -f "$(PREFIX)/bin/codex-account-switch"

clean:
	rm -rf dist
