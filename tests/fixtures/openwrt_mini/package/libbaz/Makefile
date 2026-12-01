include $(TOPDIR)/rules.mk

PKG_NAME:=libbaz
PKG_VERSION:=0.9.1
PKG_RELEASE:=2
PKG_SOURCE:=libbaz-$(PKG_VERSION).tar.gz
PKG_SOURCE_URL:=https://example.invalid/libbaz
PKG_HASH:=1111111111111111111111111111111111111111111111111111111111111111
PKG_LICENSE:=BSD-2-Clause
PKG_MAINTAINER:=Fixture Author <fixture@example.invalid>

include $(INCLUDE_DIR)/package.mk

define Package/libbaz
  SECTION:=libs
  CATEGORY:=Libraries
  SUBMENU:=Core
  TITLE:=Fixture baz library
  URL:=https://example.invalid/libbaz
  DEPENDS:=
endef

$(eval $(call BuildPackage,libbaz))
