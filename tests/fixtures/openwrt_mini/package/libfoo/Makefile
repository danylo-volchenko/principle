include $(TOPDIR)/rules.mk

PKG_NAME:=libfoo
PKG_VERSION:=1.2.3
PKG_RELEASE:=4
PKG_SOURCE:=libfoo-$(PKG_VERSION).tar.gz
PKG_SOURCE_URL:=https://example.invalid/libfoo
PKG_HASH:=0000000000000000000000000000000000000000000000000000000000000000
PKG_LICENSE:=MIT
PKG_MAINTAINER:=Fixture Author <fixture@example.invalid>

include $(INCLUDE_DIR)/package.mk

define Package/libfoo
  SECTION:=libs
  CATEGORY:=Libraries
  TITLE:=Fixture utility library
  URL:=https://example.invalid/libfoo
  DEPENDS:=+libbaz
  PROVIDES:=libfoo-virtual
  CONFLICTS:=libfoo-legacy
  VARIANT:=full
endef

define Package/libfoo/description
 Fixture utility library used by the OpenWrt connector tests.
endef

# A nested-looking helper block must not become a package node.
define Package/libfoo/install
	$(INSTALL_DIR) $(1)/usr/lib
	$(INSTALL_DATA) $(PKG_BUILD_DIR)/libfoo.so $(1)/usr/lib/
endef

$(eval $(call BuildPackage,libfoo))
