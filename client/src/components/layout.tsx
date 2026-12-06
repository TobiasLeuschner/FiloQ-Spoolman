import { ThemedLayout, ThemedSider, ThemedTitle } from "@refinedev/antd";
import { useTranslate } from "@refinedev/core";
import { Footer } from "antd/es/layout/layout";
import Logo from "../icon.svg?react";
import { Header } from "./header";
import { Version } from "./version";

const SpoolmanFooter = () => {
  const t = useTranslate();

  return (
    <Footer style={{ textAlign: "center" }}>
      <div
        style={{
          display: "flex",
          justifyContent: "center",
          alignItems: "center",
          flexDirection: "row",
          gap: "2em",
        }}
      >
        <div>
          {t("version")} <Version />
        </div>
      </div>
    </Footer>
  );
};

export const SpoolmanLayout = ({ children }: { children: React.ReactNode }) => (
  <ThemedLayout
    Header={() => <Header sticky />}
    Sider={() => (
      <ThemedSider
        fixed
        Title={({ collapsed }) => <ThemedTitle collapsed={collapsed} text="FiloQ Spoolman" icon={<Logo />} />}
      />
    )}
    Footer={() => <SpoolmanFooter />}
  >
    {children}
  </ThemedLayout>
);
