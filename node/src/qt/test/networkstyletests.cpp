// Copyright (c) 2026 The Quagentum developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

#include <qt/test/networkstyletests.h>

#include <qt/guiconstants.h>
#include <qt/networkstyle.h>
#include <util/chaintype.h>

#include <memory>
#include <vector>

#include <QString>
#include <QTest>

namespace {
//! The switch has no default, so adding a ChainType without listing it here is a compiler warning.
bool Listed(ChainType c)
{
    switch (c) {
    case ChainType::MAIN:
    case ChainType::TESTNET:
    case ChainType::SIGNET:
    case ChainType::REGTEST:
    case ChainType::TESTNET4:
    case ChainType::LAB:
    case ChainType::LABREG:
    case ChainType::QGTM:
    case ChainType::QGTMTEST:
        return true;
    }
    return false;
}
const std::vector<ChainType> ALL{ChainType::MAIN, ChainType::TESTNET, ChainType::SIGNET, ChainType::REGTEST, ChainType::TESTNET4,
                                 ChainType::LAB, ChainType::LABREG, ChainType::QGTM, ChainType::QGTMTEST};
} // namespace

// GuiMain asserts when a network has no style: the wallet would abort at start on that network.
void NetworkStyleTests::everyChainHasAStyle()
{
    for (const ChainType c : ALL) {
        QVERIFY(Listed(c));
        std::unique_ptr<const NetworkStyle> style{NetworkStyle::instantiate(c)};
        QVERIFY2(style, ChainTypeToString(c).c_str());
        QVERIFY(style->getAppName().startsWith("Quagentum-Qt"));
        // only the Quagentum main network has no tag in the window title
        QCOMPARE(style->getTitleAddText().isEmpty(), c == ChainType::QGTM);
    }
}

// Settings are stored under these names; "Bitcoin" would share them with a Bitcoin Core wallet on the same PC.
void NetworkStyleTests::namesAreNotBitcoin()
{
    QCOMPARE(QString(QAPP_ORG_NAME), QString("Quagentum"));
    QCOMPARE(QString(QAPP_ORG_DOMAIN), QString("quagentum.com"));
    QVERIFY(!QString(QAPP_APP_NAME_DEFAULT).contains("Bitcoin"));
}
