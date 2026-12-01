include $(TOPDIR)/rules.mk

PKG_NAME:=demo
PKG_VERSION:=2.0.0
PKG_RELEASE:=3
PKG_SOURCE:=demo-$(PKG_VERSION).tar.gz
PKG_SOURCE_URL:=https://example.invalid/demo
PKG_HASH:=2222222222222222222222222222222222222222222222222222222222222222
PKG_LICENSE:=GPL-2.0-only
PKG_MAINTAINER:=Fixture Author <fixture@example.invalid>

include $(INCLUDE_DIR)/package.mk

define Package/demo
  SECTION:=utils
  CATEGORY:=Utilities
  TITLE:=Fixture demo program
  URL:=https://example.invalid/demo
  DEPENDS:=+libfoo +libbar
endef

define Package/demo-tools
  SECTION:=utils
  CATEGORY:=Utilities
  SUBMENU:=Tools
  TITLE:=Fixture demo tools
  TITLE += (extended)
  DEPENDS:= \
	+libfoo \
	+PACKAGE_bar:libbaz \
	+@DEMO_FEATURE
  VARIANT:=tools
  PROVIDES:=demo-utils
  CONFLICTS:=demo-legacy
endef

$(eval $(call BuildPackage,demo))
$(eval $(call BuildPackage,demo-tools))
