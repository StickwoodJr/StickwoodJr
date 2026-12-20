<p align="center">
  <img src="matrix_banner.gif" alt="Golden Stickwood Matrix Banner" width="100%" />
</p>

# Hi, I'm Golden 👋

I'm in the Computer Systems Technology program at Seneca Polytechnic with an interest in systems administration, networking, and cybersecurity. In January, I'm starting a co-op at Fundserv as a Junior Desktop Administrator.

Before studying IT, I ran a small business, so I'm used to working directly with clients and figuring things out on my own when something goes wrong.

---

## What I'm Working On

- **Two-Node Homelab:** I'm moving my homelab from one node to two. A Beelink mini PC running Debian 13 hosts a virtualized Cisco IOL-XE router, wired over an 802.1Q VLAN trunk to a repurposed mining rig running KVM/QEMU VMs for DMZ and personal services. Cisco Zone-Based Policy Firewall and host nftables keep lab traffic off my home network, and public services go through Cloudflare Tunnels so no ports have to be opened on my home router.
- **Antigravity Usage Monitor:** A fork and UI mod for Google Antigravity (Desktop, IDE, and the agy CLI), put together by merging existing community projects and removing the host patching and credential scraping. It tracks token usage, context windows, quotas, speed, and subagent activity.
- **USB4 NVMe Direct-Boot on Linux:** The Linux Thunderbolt driver was resetting the PCIe tunnel mid-boot whenever I tried booting off an external USB4 NVMe drive. I scripted a dracut fix to stop the reset, so I get full PCIe Gen 4 x4 speeds (~3.6 GB/s) for multi-VM school labs without touching my internal Windows drive.
- **DNS Spoofing Attack & Detection:** For a SEC320 class lab, I set up a two-subnet VMware network (WAN and LAN) where a Kali VM runs a DNS spoofing attack against a Windows 10 VM behind an Ubuntu router using arpspoof, iptables, tc netem, and Metasploit. Custom Suricata rules catch it on the router and feed into Wazuh SIEM along with Windows Sysmon logs.

---

## Skills & Tools

**Operating Systems:** ![Debian](https://img.shields.io/badge/-Debian-A81D33?logo=debian&logoColor=white) ![Ubuntu](https://img.shields.io/badge/-Ubuntu-E95420?logo=ubuntu&logoColor=white) ![Windows](https://img.shields.io/badge/-Windows-0078D6?logo=windows&logoColor=white) ![Windows Server](https://img.shields.io/badge/-Windows%20Server-0078D6?logo=windows&logoColor=white) ![Cisco IOS](https://img.shields.io/badge/-Cisco%20IOS-1BA0D7?logo=cisco&logoColor=white)

**Networking & Security:** ![Active Directory](https://img.shields.io/badge/-Active%20Directory-0078D4?logo=microsoft&logoColor=white) ![WireGuard](https://img.shields.io/badge/-WireGuard-88171A?logo=wireguard&logoColor=white) ![Cloudflare](https://img.shields.io/badge/-Cloudflare-F38020?logo=cloudflare&logoColor=white) ![Wireshark](https://img.shields.io/badge/-Wireshark-1679A7?logo=wireshark&logoColor=white) ![Nmap](https://img.shields.io/badge/-Nmap-2C2D72?logo=nmap&logoColor=white)

**AI Tooling:** ![Claude Code](https://img.shields.io/badge/-Claude%20Code-D97706?logo=anthropic&logoColor=white) ![Antigravity](https://img.shields.io/badge/-Antigravity-4285F4?logo=google&logoColor=white) ![Google Gemini](https://img.shields.io/badge/-Google%20Gemini-8E75B2?logo=googlegemini&logoColor=white) ![NotebookLM](https://img.shields.io/badge/-NotebookLM-4285F4?logo=google&logoColor=white) ![Codex](https://img.shields.io/badge/-Codex-412991?logo=openai&logoColor=white) ![MCP](https://img.shields.io/badge/-MCP-181717?logo=anthropic&logoColor=white)

**Virtualization & Cloud:** ![KVM / QEMU](https://img.shields.io/badge/-KVM%20%2F%20QEMU-FF6600?logo=qemu&logoColor=white) ![Docker](https://img.shields.io/badge/-Docker-2496ED?logo=docker&logoColor=white) ![VMware](https://img.shields.io/badge/-VMware-607078?logo=vmware&logoColor=white) ![Azure](https://img.shields.io/badge/-Azure-0078D4?logo=microsoftazure&logoColor=white)

**Scripting & Automation:** ![Bash](https://img.shields.io/badge/-Bash-4EAA25?logo=gnubash&logoColor=white) ![PowerShell](https://img.shields.io/badge/-PowerShell-5391FE?logo=powershell&logoColor=white) ![Git](https://img.shields.io/badge/-Git-F05032?logo=git&logoColor=white)

---

## Featured Projects

| Repository | Description |
| :--- | :--- |
| [**homelab-public**](https://github.com/StickwoodJr/homelab-public) | My single-node Debian 13, KVM/QEMU, and Cisco IOSv homelab setup, currently moving over to a two-node Cisco IOL-XE build. |
| [**colab-llm**](https://github.com/StickwoodJr/colab-llm) | Python CLI and TUI to run abliterated LLMs on Google Colab over SSH instead of messing with notebooks and Cloudflare tunnels. |
| [**antigravity-usage-monitor**](https://github.com/StickwoodJr/antigravity-usage-monitor) | Usage monitor fork and UI mod for Google Antigravity (Desktop, IDE, and the agy CLI), minus the host patching and credential scraping. |
| [**usb4-nvme-direct-boot**](https://github.com/StickwoodJr/usb4-nvme-direct-boot) | Dracut fix and write-up to stop the Linux Thunderbolt driver from resetting a USB4 NVMe drive mid-boot. |
| [**dns-spoofing-attack-detection**](https://github.com/StickwoodJr/dns-spoofing-attack-detection) | SEC320 VMware lab where Kali spoofs DNS across two subnets, caught with Suricata, Wazuh, Sysmon, and Wireshark. |

---

## Connect

- 👔 [LinkedIn](https://www.linkedin.com/in/golden-q-stickwood/)
- 📍 Greater Toronto Area, Ontario, Canada

<!---
StickwoodJr/StickwoodJr is a ✨ special ✨ repository because its `README.md` (this file) appears on your GitHub profile.
You can click the Preview link to take a look at your changes.
--->
