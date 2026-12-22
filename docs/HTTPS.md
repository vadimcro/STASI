# HTTPS access from parent devices

The dashboard runs on the monitored Windows PC. That PC creates its own local certificate authority (CA) and a server certificate for its private IPv4 address. The exported public CA certificate lets a parent device recognize the dashboard. The parent password controls who can make changes.

**Trust only a certificate you exported yourself from the intended PC.** Installing a root certificate changes the trust settings on the receiving device. Use a parent-controlled device and a trusted transfer method. Keep the dashboard on the home network. Do not forward port 8443 through your router or dismiss browser certificate warnings.

## Export and save the certificate

1. On the monitored PC, sign in as the parent administrator. Open **Open STASI Admin.cmd** and select **LAN dashboard**.
2. Enable the dashboard if necessary. Copy the complete **Dashboard address** shown in the read-only box. For example, `https://192.168.1.50:8443` requires that specific address and port.
3. Click **Export certificate**. Open the administrator's **Downloads** folder. For this example the exported file is `Screen Time 192.168.1.50.cer`. The earlier Screen Time name is expected. Exporting again to the same address replaces that file in Downloads.
4. Double-click the file on the source PC and inspect its details. Record the certificate's full name, which includes the PC address and a short random suffix, along with its validity dates and thumbprint. Close the viewer. The export does not require a password.
5. Keep a copy of the public .cer file in a private parent folder for that PC. Put the dashboard URL and export date beside it. A folder per PC and issue date helps distinguish renewals. Keep the password separately.
6. Transfer only the .cer file, for example by USB drive, direct USB cable or AirDrop between your own Apple devices. Never copy the protected data folder, a private key, a .pem file, a .pfx file or the entire STASI installation as a certificate.
7. On the receiving device, compare the name and address with your record. Where shown, compare the same fingerprint type on both devices. If the issuer or fingerprint is unexpected, stop and re-export from the correct PC.

Repeat for each monitored PC. For two PCs and two parent devices, export two certificates and install both on each parent device. You can reuse the same verified .cer for additional parent devices while that identity remains current.

## macOS

1. On the parent Mac, save the .cer file locally. Use Spotlight to open **Keychain Access** and select the **login** keychain.
2. Drag the .cer file onto the selected keychain. In **Certificates**, search for the PC's address and match the full certificate name to the one recorded during export.
3. Double-click the correct certificate and expand **Trust**. For **Secure Sockets Layer (SSL)** choose **Always Trust**. Leave other purposes at their defaults. Close the details window and authenticate to save.
4. Quit and reopen the browser. Open the exact HTTPS address from the Windows panel.
5. If importing fails, search the login and System keychains for an existing matching certificate before trying again. If the exact certificate is present, check its SSL trust setting. If the identity differs, recheck the source PC. Do not delete every certificate with a similar name.

Apple explains how to import a certificate and how to edit its trust settings. [Add a certificate](https://support.apple.com/en-euro/guide/keychain-access/kyca2431/mac) and [change trust settings](https://support.apple.com/en-euro/guide/keychain-access/kyca11871/mac).

## Android phones and tablets

1. Save the verified .cer to the parent device's Downloads folder. Use the personal profile. Confirm the phone has a screen lock.
2. Open **Settings** and search for **Install a certificate**. On Pixel, look under **Security & privacy → More security & privacy → Encryption & credentials**. On Samsung, look under **Security and privacy → More security settings → Install from device storage**. Menu names vary by model.
3. Select **CA certificate**. The Wi-Fi and VPN/client certificate options are for different uses. Review the warning, confirm the source, authenticate with your screen lock and select the .cer file.
4. If prompted for a label, use a distinct PC name and address. If asked for a private-key password, cancel and check that you selected CA certificate and the exported .cer.
5. Connect to the home Wi-Fi and reopen Chrome. Visit the saved HTTPS address. A managed device or individual browser may restrict user-installed roots. Use another trusted parent device if the policy prevents installation.

Google documents the certificate settings and the CA option on Pixel and Samsung. [Android certificate management](https://support.google.com/pixelphone/answer/2844832?hl=en) and [Pixel and Samsung CA menus](https://support.google.com/device-usage-study-help/answer/15713321?co=GENIE.Platform%3DAndroid). Only the settings paths apply here. STASI requires no VPN or study app.

## Windows parent laptop or desktop

1. Sign into the parent's Windows account. Open the exported .cer file and inspect the certificate. Select **Install Certificate**.
2. Choose **Current User**. This keeps the trust change scoped to the signed-in parent. Choose the option to select the certificate store manually.
3. Browse to **Trusted Root Certification Authorities**. Choose **Next**, review the details and select **Finish**. Approve only if the certificate matches the one you exported.
4. Close and reopen Edge or Chrome and open the dashboard address. To inspect the user store later, press Windows + R, enter `certmgr.msc` and expand **Trusted Root Certification Authorities → Certificates**.

Microsoft describes the scope and risks of trusting a root. [Windows certificate stores](https://learn.microsoft.com/en-us/windows-server/identity/ad-cs/inspect-certificates-manage-certificate-stores) and [user versus machine stores](https://learn.microsoft.com/en-us/windows-hardware/drivers/install/local-machine-and-current-user-certificate-stores).

## iPhone and iPad

1. Transfer the verified .cer file to the device. Open it and allow the certificate profile to be downloaded. Install one profile at a time.
2. Open **Settings → Profile Downloaded** and review the certificate name. Choose **Install** and enter the device passcode. If the prompt has disappeared, open the file again.
3. Open **Settings → General → About → Certificate Trust Settings**. Enable full trust for the matching root only. Installing the profile alone leaves the manual SSL trust step outstanding.
4. Open Safari on the home Wi-Fi and use the exact dashboard address.

Apple describes both steps. [Install a profile](https://support.apple.com/en-us/102400) and [enable certificate trust](https://support.apple.com/en-us/102390).

## Firefox on a parent computer

First complete the operating system steps above. If Firefox alone rejects the certificate, look under **Settings → Privacy & Security** for certificate settings, including Advanced settings where shown. Check whether Firefox is allowed to trust third-party roots installed in the operating system. A managed browser may limit this. Keep certificate verification enabled. [Mozilla's certificate guidance](https://support.mozilla.org/en-US/kb/automatically-trust-third-party-certificates).

## Check the connection

1. Keep the monitored PC awake and protection running. The parent device must be able to reach the same private subnet. Guest Wi-Fi, client isolation or some VPN settings can block local connections.
2. Use the exact HTTPS URL displayed in Admin, including port 8443. The certificate names the IPv4 address. A hostname, localhost, another PC's address or an old bookmark can produce a mismatch.
3. Expect the STASI logo and sign-in page, or an existing signed-in session, without a certificate warning. Enter the dashboard password only after verification succeeds. Confirm the child name before changing settings.
4. Bookmark the address separately for each child. Sign out on shared devices. The dashboard also expires after ten idle minutes.

## Renew or replace a certificate

The server certificate lasts **365 days from generation**. Its local root lasts **730 days**. The server's shorter lifetime determines when you must renew. The export date can be later than the generation date.

- **Routine upgrade or reboot** — Reuse the bookmark and installed root if the PC's identity and address have not changed. Starting protection uses the saved identity. Exporting a certificate alone does not renew it.
- **Planned renewal** — Set a reminder for day 360 after the original setup. From day 360 onward, open **LAN dashboard** on the monitored PC while protection is running. Confirm the address, leave the password blank to keep it and choose **Enable or update**. STASI creates a new identity. Export the new .cer and install it on every parent device, then verify and retire the old root.
- **Changed address or missing identity files** — At the monitored PC, correct the private IPv4 address and use **Enable or update**. This also generates a replacement identity when needed. Export and trust the new root. Update bookmarks if the address changed.
- **New parent phone or laptop** — Export the current public certificate again, or use the matching saved copy. An extra device does not require a replacement identity.
- **Change password** — The web dashboard changes the password without replacing the certificate. In local Admin, **Enable or update** also checks the address, file availability and 360-day renewal threshold.

## Troubleshoot and remove old trust

- **Page cannot be reached** — Check the Windows PC is awake, the service is running, the LAN dashboard is enabled and the URL matches. Check the Admin status and event log. A certificate import cannot fix an unreachable PC.
- **Certificate or privacy warning** — Stop before entering the password. Compare the address, both devices' clocks, the certificate dates, the trust scope and the specific PC's root. If the identity has changed, verify and install the new export. Do not create a permanent browser exception.
- **Forgotten password** — Reset it from the local parent administrator account. A new certificate cannot reset a password.
- **Removing old trust** — Verify the exact old name, suffix and fingerprint. On macOS delete that certificate from the selected keychain. On Windows remove it from the current user's trusted roots. On Android find the specific user-installed CA in trusted credentials. On iPhone or iPad remove that profile from **Settings → General → VPN & Device Management**. Remove only the retired entry. [Apple profile management](https://support.apple.com/en-gb/guide/iphone/iph6c493b19/ios).
