include $(TOPDIR)/rules.mk

PKG_NAME:=app
PKG_VERSION:=0.1.0
PKG_RELEASE:=1
PKG_SOURCE:=app-$(PKG_VERSION).tar.gz
PKG_SOURCE_URL:=https://example.invalid/app
PKG_HASH:=3333333333333333333333333333333333333333333333333333333333333333
PKG_LICENSE:=Apache-2.0
PKG_MAINTAINER:=Fixture Author <fixture@example.invalid>

include $(INCLUDE_DIR)/package.mk

define Package/app
  SECTION:=utils
  CATEGORY:=Utilities
  TITLE:=Fixture application
  DEPENDS:=+libfoo +libfoo-virtual +PACKAGE_feature:libconditional +missing-dep @TARGET_x86 @!LINUX_5_15 +@APP_FEATURE
  CONFLICTS:=demo
endef

$(eval $(call BuildPackage,app))
