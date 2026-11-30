"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  AppShell, Group, Text, NavLink, Stack, Avatar, Menu, UnstyledButton, Box, ActionIcon, Tooltip, Divider,
  Modal, Button,
} from "@mantine/core";
import {
  IconMessage, IconFolders, IconUsers, IconListDetails, IconChevronDown, IconLogout, IconUser, IconBooks,
  IconLayoutSidebarLeftCollapse, IconLayoutSidebarLeftExpand,
} from "@tabler/icons-react";
import { Me, canUsePanel } from "@/lib/api";
import { initials, logout } from "@/lib/auth";
import { APP_NAME } from "@/lib/config";

export type View = "chat" | "collections" | "users" | "audit" | "account";

export const NAV_WIDTH = 250;
export const NAV_COLLAPSED = 68;
export const EASE = "260ms cubic-bezier(.4,0,.2,1)";
const STORAGE_KEY = "nav_collapsed";

/**
 * Wspólny układ stron po zalogowaniu: górny pasek (zwijanie menu, nazwa, menu użytkownika)
 * i boczne menu zależne od roli. side – dodatkowa treść pod menu (np. lista kolekcji),
 * footer – element przyklejony do dołu menu. children może być funkcją, która dostaje stan zwinięcia.
 */
export default function AppLayout({ me, active, headerExtra, side, footer, fullHeight, children }: {
  me: Me; active: View; headerExtra?: React.ReactNode; side?: React.ReactNode; footer?: React.ReactNode;
  fullHeight?: boolean; children: React.ReactNode | ((collapsed: boolean) => React.ReactNode);
}) {
  const router = useRouter();
  // Układ renderuje się dopiero po stronie przeglądarki (strony czekają na dane konta), więc stan menu można odczytać od razu.
  const [collapsed, setCollapsed] = useState(() => {
    try { return typeof window !== "undefined" && localStorage.getItem(STORAGE_KEY) === "1"; } catch { return false; }
  });
  const [animate, setAnimate] = useState(false);
  const [confirmLogout, setConfirmLogout] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);

  // Stan menu zapamiętany w przeglądarce; animacja włączana dopiero po wczytaniu, żeby nie „skakało”.
  useEffect(() => {
    const t = setTimeout(() => setAnimate(true), 50);
    return () => clearTimeout(t);
  }, []);
  function toggle() {
    setCollapsed(c => {
      try { localStorage.setItem(STORAGE_KEY, c ? "0" : "1"); } catch {}
      return !c;
    });
  }

  const nav = [
    { key: "chat", href: "/chat", label: "Rozmowa", icon: IconMessage, show: true },
    { key: "collections", href: "/collections", label: "Kolekcje", icon: IconFolders, show: canUsePanel(me) },
    { key: "users", href: "/users", label: "Użytkownicy", icon: IconUsers, show: me.is_admin },
    { key: "audit", href: "/audit", label: "Rejestr operacji", icon: IconListDetails, show: me.is_admin },
  ].filter(n => n.show);

  const transition = animate ? EASE : "0ms";
  const width = collapsed ? NAV_COLLAPSED : NAV_WIDTH;

  return (
    <AppShell header={{ height: 56 }} navbar={{ width, breakpoint: 0 }} padding={fullHeight ? 0 : "lg"}
      transitionDuration={animate ? 260 : 0} transitionTimingFunction="cubic-bezier(.4,0,.2,1)">
      <Modal opened={confirmLogout} onClose={() => setConfirmLogout(false)} title="Wylogować się?" size="sm">
        <Text size="sm" c="dimmed" mb="lg">Rozmowa zapisana w tej karcie zostanie wyczyszczona.</Text>
        <Group justify="flex-end" gap="xs">
          <Button variant="default" onClick={() => setConfirmLogout(false)}>Anuluj</Button>
          <Button loading={loggingOut} onClick={() => { setLoggingOut(true); logout(router); }}>Wyloguj</Button>
        </Group>
      </Modal>

      <AppShell.Header px="md">
        <Group h="100%" justify="space-between" wrap="nowrap">
          <Group gap={10} wrap="nowrap">
            <Tooltip label={collapsed ? "Rozwiń menu" : "Zwiń menu"}>
              <ActionIcon variant="subtle" color="gray" size="lg" onClick={toggle} aria-label={collapsed ? "Rozwiń menu" : "Zwiń menu"}>
                {collapsed ? <IconLayoutSidebarLeftExpand size={20} /> : <IconLayoutSidebarLeftCollapse size={20} />}
              </ActionIcon>
            </Tooltip>
            <Link href="/chat" style={{ color: "inherit", textDecoration: "none" }}>
              <Group gap={8} wrap="nowrap">
                <IconBooks size={22} stroke={1.6} />
                <Text fw={600} size="lg">{APP_NAME}</Text>
              </Group>
            </Link>
          </Group>
          <Group gap="md" wrap="nowrap">
            {headerExtra}
            <Menu position="bottom-end" width={200}>
              <Menu.Target>
                <UnstyledButton aria-label="Menu użytkownika" data-testid="user-menu">
                  <Group gap={8} wrap="nowrap">
                    <Avatar size={32} radius="xl" color="dark">{initials(me.full_name, me.email)}</Avatar>
                    <Box visibleFrom="xs">
                      <Text size="sm" fw={500} lh={1.2}>{me.full_name || me.email}</Text>
                      <Text size="xs" c="dimmed" lh={1.2}>{me.is_admin ? "administrator" : "użytkownik"}</Text>
                    </Box>
                    <IconChevronDown size={14} />
                  </Group>
                </UnstyledButton>
              </Menu.Target>
              <Menu.Dropdown>
                <Menu.Label>{me.email}</Menu.Label>
                <Menu.Item leftSection={<IconUser size={16} />} component={Link} href="/account">Moje konto</Menu.Item>
                <Menu.Item leftSection={<IconLogout size={16} />} onClick={() => setConfirmLogout(true)}>Wyloguj</Menu.Item>
              </Menu.Dropdown>
            </Menu>
          </Group>
        </Group>
      </AppShell.Header>

      <AppShell.Navbar p="sm" style={{ transition: `width ${transition}`, display: "flex", flexDirection: "column", overflow: "hidden" }}>
        <Stack gap={4} component="nav" aria-label="Menu główne">
          {nav.map(({ key, href, label, icon: Icon }) => collapsed ? (
            <Tooltip key={key} label={label} position="right">
              <ActionIcon component={Link} href={href} size={44} variant={active === key ? "light" : "subtle"}
                color={active === key ? "dark" : "gray"} aria-label={label} data-active={active === key || undefined}>
                <Icon size={20} />
              </ActionIcon>
            </Tooltip>
          ) : (
            <NavLink key={key} component={Link} href={href} label={label} leftSection={<Icon size={18} />}
              active={active === key} variant="light" color="dark" style={{ borderRadius: 10 }} />
          ))}
        </Stack>
        {!collapsed && side && (
          <>
            <Divider my="sm" />
            <Box style={{ flex: 1, overflowY: "auto", minHeight: 0 }}>{side}</Box>
          </>
        )}
        {!collapsed && footer && (
          <Box pt="sm" mt={side ? 0 : "auto"} style={{ borderTop: "1px solid var(--mantine-color-gray-2)" }}>{footer}</Box>
        )}
      </AppShell.Navbar>

      <AppShell.Main bg="gray.0" style={{ transition: `padding-left ${transition}` }}
        h={fullHeight ? "100dvh" : undefined} display={fullHeight ? "flex" : undefined}>
        <Box className="fade-in" display={fullHeight ? "flex" : undefined} style={fullHeight ? { flex: 1, minHeight: 0 } : undefined}>
          {typeof children === "function" ? children(collapsed) : children}
        </Box>
      </AppShell.Main>
    </AppShell>
  );
}
