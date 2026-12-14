APP_NAME    = AI Subscription Manager
BUNDLE      = .build.noindex/$(APP_NAME).app
PREFIX     ?= /usr/local
VERSION    := $(shell /usr/libexec/PlistBuddy -c 'Print CFBundleShortVersionString' app/Info.plist)
DMG         = dist/SubscriptionManager.dmg
SOURCES     = app/main.swift app/AccountService.swift app/AccountOperation.swift app/UI/MenuPanel.swift

.PHONY: build clean dmg install install-cli uninstall test

build:
	mkdir -p "$(BUNDLE)/Contents/MacOS" "$(BUNDLE)/Contents/Resources"
	# One universal binary that runs on Apple silicon and Intel Macs with macOS 13 or later.
	swiftc -O -target arm64-apple-macos13 -o .build.noindex/app-arm64 $(SOURCES)
	swiftc -O -target x86_64-apple-macos13 -o .build.noindex/app-x86_64 $(SOURCES)
	lipo -create -output "$(BUNDLE)/Contents/MacOS/$(APP_NAME)" .build.noindex/app-arm64 .build.noindex/app-x86_64
	cp app/Info.plist "$(BUNDLE)/Contents/Info.plist"
	cp app/AppIcon.icns "$(BUNDLE)/Contents/Resources/AppIcon.icns"
	cp bin/codex-account-switch "$(BUNDLE)/Contents/Resources/codex-account-switch"
	cp bin/codex-project-state.py "$(BUNDLE)/Contents/Resources/codex-project-state.py"
	cp bin/account-switcher "$(BUNDLE)/Contents/Resources/account-switcher"
	cp -R account_switcher "$(BUNDLE)/Contents/Resources/"
	find "$(BUNDLE)/Contents/Resources/account_switcher" -name __pycache__ -type d -exec rm -rf {} +
	chmod +x "$(BUNDLE)/Contents/Resources/account-switcher"
	chmod +x "$(BUNDLE)/Contents/Resources/codex-account-switch"
	codesign --force --deep -s - "$(BUNDLE)"
	@echo "Built $(BUNDLE)"

# Drag-to-Applications disk image for a GitHub release, with its checksum.
dmg: build
	rm -rf dist/dmg && mkdir -p dist/dmg
	ditto "$(BUNDLE)" "dist/dmg/$(APP_NAME).app"
	ln -s /Applications dist/dmg/Applications
	hdiutil create -quiet -volname "AI Subscription Manager $(VERSION)" -srcfolder dist/dmg -ov -format UDZO "$(DMG)"
	rm -rf dist/dmg
	cd dist && shasum -a 256 "$(notdir $(DMG))" > "$(notdir $(DMG)).sha256"
	@echo "Built $(DMG)"

install: build
	/usr/bin/python3 bin/install-app.py "$(BUNDLE)"
	@echo "Installed to /Applications. Launch it from Spotlight or:"
	@echo "  open -a \"$(APP_NAME)\""

install-cli:
	ln -sfn "/Applications/$(APP_NAME).app/Contents/Resources/codex-account-switch" "$(PREFIX)/bin/codex-account-switch"
	ln -sfn "/Applications/$(APP_NAME).app/Contents/Resources/account-switcher" "$(PREFIX)/bin/account-switcher"
	@echo "Installed both CLI links in $(PREFIX)/bin"

uninstall:
	rm -rf "/Applications/$(APP_NAME).app"
	rm -f "$(PREFIX)/bin/codex-account-switch" "$(PREFIX)/bin/account-switcher"

clean:
	rm -rf .build.noindex

test:
	/usr/bin/python3 -m unittest discover -s tests -v
	zsh -n bin/codex-account-switch
	mkdir -p .build.noindex
	swiftc -o .build.noindex/operation-tests app/AccountService.swift app/AccountOperation.swift tests/AccountOperationTests.swift
	.build.noindex/operation-tests
