include $(TOPDIR)/rules.mk

PKG_NAME:=templates
PKG_VERSION:=1.0.0
PKG_RELEASE:=1
PKG_LICENSE:=MIT
PKG_MAINTAINER:=Fixture Author <fixture@example.invalid>

include $(INCLUDE_DIR)/package.mk

# Shared template pulled in with $(call Package/shared/Default).
define Package/shared/Default
  SECTION:=libs
  CATEGORY:=Libraries
  TITLE:=Shared template title
  DEPENDS:=+libbaz
  URL:=https://example.invalid/shared
endef

define Package/inherit
  $(call Package/shared/Default)
endef

define Package/inherit-plus
  $(call Package/shared/Default)
  TITLE:=Overridden title
  DEPENDS+=+libfoo
endef

# Mutual recursion must be stopped by the cycle guard.
define Package/cycle-a/Default
  TITLE:=Cycle A
  $(call Package/cycle-b/Default)
endef

define Package/cycle-b/Default
  CATEGORY:=Cycles
  $(call Package/cycle-a/Default)
endef

define Package/cycle-main
  $(call Package/cycle-a/Default)
  TITLE+= main
endef

# Template used by the one-line Package/oneline definition below.
define Package/oneline-default
  SECTION:=utils
  CATEGORY:=Utilities
  TITLE:=$(1)
  DEPENDS:=$(2)
endef

Package/oneline = $(call Package/oneline-default,One line package,+libbaz,@TARGET_x86)

$(eval $(call BuildPackage,inherit))
$(eval $(call BuildPackage,inherit-plus))
$(eval $(call BuildPackage,cycle-main))
$(eval $(call BuildPackage,oneline))
